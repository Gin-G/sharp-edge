"""Sign in with Google — the authorization-code flow, server side.

The browser is sent to Google and comes back to /auth/google/callback with a
one-time code, which is exchanged here for an ID token. The result is a uid of
``google:<sub>`` in the signed session cookie, the same slot the anonymous uid
used to occupy, so every per-user query works unchanged.

``sub`` is the key rather than the email because Google guarantees it never
changes or gets reassigned; an email address can do both.
"""

import base64
import hashlib
import secrets
from urllib.parse import urlencode

import httpx
import jwt

from .config import settings

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
UID_PREFIX = "google:"


class SignInError(Exception):
    """The sign-in could not be completed; safe to log, holds no secrets."""


def safe_next(path: str | None) -> str:
    """A path on our own frontend, or "/" — never another site.

    ``//host`` and ``/\\host`` both navigate off-site in a browser, and control
    characters are stripped before parsing, so all of them fall back.
    """
    if (not path or not path.startswith("/") or path.startswith("//")
            or "\\" in path or any(ord(c) < 32 for c in path)):
        return "/"
    return path


def begin(next_path: str | None) -> tuple[str, dict]:
    """The Google URL to redirect to, and what to remember until the callback."""
    pending = {
        "state": secrets.token_urlsafe(24),
        "nonce": secrets.token_urlsafe(24),
        "verifier": secrets.token_urlsafe(48),
        "next": safe_next(next_path),
    }
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(pending["verifier"].encode()).digest()
    ).rstrip(b"=").decode()
    url = AUTHORIZE_URL + "?" + urlencode({
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": pending["state"],
        "nonce": pending["nonce"],
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        # Without this a shared browser silently reuses whoever is signed in.
        "prompt": "select_account",
    })
    return url, pending


async def _exchange(code: str, verifier: str) -> str:
    async with httpx.AsyncClient(timeout=15) as client:
        res = await client.post(TOKEN_URL, data={
            "code": code,
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "redirect_uri": settings.google_redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        })
    if res.status_code != 200:
        raise SignInError(f"token exchange returned HTTP {res.status_code}")
    token = res.json().get("id_token")
    if not token:
        raise SignInError("token response had no id_token")
    return token


def _claims(id_token: str, nonce: str) -> dict:
    """Validate the ID token's claims.

    The signature is not checked, which is correct only because the token came
    straight from Google's token endpoint over TLS (OpenID Connect Core
    3.1.3.7). Never pass a token here that arrived through the browser.
    """
    try:
        claims = jwt.decode(
            id_token,
            audience=settings.google_client_id,
            leeway=60,
            options={"verify_signature": False, "verify_aud": True,
                     "verify_exp": True, "require": ["aud", "exp", "iss", "sub"]},
        )
    except jwt.InvalidTokenError as e:
        raise SignInError(f"bad ID token: {e}")
    if claims["iss"] not in ISSUERS:
        raise SignInError("ID token was not issued by Google")
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise SignInError("ID token nonce does not match")
    return claims


async def finish(pending: dict | None, state: str | None, code: str | None) -> dict:
    """Complete the callback. Returns the session contents for this user."""
    if not pending or not state or not code:
        raise SignInError("no sign-in in progress")
    if not secrets.compare_digest(state.encode(), pending["state"].encode()):
        raise SignInError("state does not match")
    try:
        id_token = await _exchange(code, pending["verifier"])
    except httpx.HTTPError as e:
        raise SignInError(f"could not reach Google: {type(e).__name__}")
    claims = _claims(id_token, pending["nonce"])
    # Only a verified address is kept: OWNER_EMAIL is matched against it.
    email = claims.get("email") if claims.get("email_verified") is True else None
    return {
        "uid": UID_PREFIX + claims["sub"],
        "email": email,
        "name": claims.get("name") or email,
        "picture": claims.get("picture"),
    }


def is_owner(user: dict) -> bool:
    owner = settings.owner_email.strip().lower()
    return bool(owner) and (user.get("email") or "").lower() == owner
