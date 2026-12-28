"""DraftKings session auth — email/password and MFA, driven through a browser.

The shape mirrors ``fanduel/auth.py`` deliberately: log in once, keep the
session, resume it after a restart, and surface a device-verification
challenge as an exception the API layer turns into an MFA prompt. What differs
is the mechanism underneath, and the difference is forced rather than chosen —
see ``browser.py`` for why an HTTP login cannot work here.

Two consequences fall out of the session being *cookies in a browser* rather
than a bearer token:

**There is no exp claim to read.** FanDuel hands back a JWT and
``FanDuelAuth._set_token`` decodes its expiry, falling back to an assumed hour.
Here the closest equivalent is the longest-lived DraftKings cookie in the
stored state, which is a decent proxy and is reported honestly through
``expiry_assumed`` when it isn't available.

**Renewal after a restart is the stored state, not a refresh token.** The
password is never persisted — same rule as FanDuel — so ``can_refresh``
reports whether the saved cookies can resume the session unaided.

Selectors are written as ordered candidate lists rather than one guess.
DraftKings' login is a React app that has been a single form and a stepped
email-then-password flow at different times, and its MFA input has appeared
both as one field and as six single-character boxes. Each is handled, because
a selector that silently matches nothing produces a timeout whose error
message explains nothing.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Optional

from . import browser as _browser

logger = logging.getLogger(__name__)

# Per the login URL captured from a real session:
#   myaccount.draftkings.com/auth/login?product=sportsbook&intendedSiteExp=US-CO-SB
LOGIN_URL = (
    "https://myaccount.draftkings.com/auth/login"
    "?product=sportsbook&intendedSiteExp=US-{state}-SB"
)

# Hosts that mean the login finished. Leaving the auth page for any DraftKings
# surface is the signal; which surface depends on returnPath.
_SUCCESS_URL = re.compile(
    r"^https://(?:sportsbook|myaccount|www)\.draftkings\.com/(?!auth/login)", re.I
)

# Verified against the live login page. The ids come first because they are
# what the page actually uses; the rest are fallbacks for when it is
# redesigned, which is the only reason they are still here.
_EMAIL_SELECTORS = (
    "#login-username-input",
    'input[name="Email"]',
    'input[type="email"]',
    'input[id*="username" i]',
    'input[id*="email" i]',
)
_PASSWORD_SELECTORS = (
    "#login-password-input",
    'input[name="Password"]',
    'input[type="password"]',
    'input[autocomplete="current-password"]',
)

# Order is load-bearing here, and not obviously so.
#
# The login page carries TWO type="submit" buttons, and "Sign Up" is the one
# that comes first in the DOM. A bare `button[type="submit"]` .first therefore
# clicks Sign Up — sending the user into registration instead of logging them
# in, with no error to explain it. Text-matched selectors must win, and the
# generic one stays only as a last resort for a redesign that drops the label.
_SUBMIT_SELECTORS = (
    'button[type="submit"]:has-text("Log In")',
    'button:has-text("Log In")',
    'button:has-text("Sign In")',
    'button:has-text("Continue")',
    'button:has-text("Next")',
    'button[type="submit"]',
)
# One-field form of the code input. The boxed variant is found separately.
_MFA_SELECTORS = (
    'input[autocomplete="one-time-code"]',
    'input[inputmode="numeric"]',
    'input[name*="code" i]',
    'input[id*="otp" i]',
    'input[id*="code" i]',
)
# Matched on the whole label: the code page can also carry "Back to Log In" and
# "Resend code", and pressing either throws the code away.
_MFA_SUBMIT = re.compile(
    r"^\s*(verify|submit|confirm|continue|next|log ?in|sign ?in)( code)?\s*$", re.I
)
_MFA_PAGE_MARKERS = re.compile(
    r"verification code|security code|we sent|check your (?:email|phone)|"
    r"two[- ]factor|enter the code",
    re.I,
)
_BOT_MARKERS = re.compile(r"access denied|reference\s*#\d+|errors\.edgesuite\.net", re.I)
# DraftKings' own page for a login request that never got an answer.
_REFUSED_MARKERS = re.compile(r"you.re off our grid", re.I)
_ERROR_SELECTORS = (
    '[role="alert"]',
    '[class*="error" i]',
    '[data-testid*="error" i]',
)


class DraftKingsAuthError(Exception):
    """Login failed for a reason worth showing the user."""


class DraftKingsMFARequired(DraftKingsAuthError):
    """DraftKings wants a verification code. The browser is held open."""


class DraftKingsBotBlocked(DraftKingsAuthError):
    """Akamai rejected the attempt before credentials were considered."""


class DraftKingsAuth:
    """One user's DraftKings session, obtained and held via a real browser."""

    def __init__(
        self,
        email: str,
        password: str,
        state: str = "CO",
        session_key: Optional[str] = None,
        storage_state: Optional[dict] = None,
        device: Optional[dict] = None,
    ):
        self.email = email
        self.password = password
        self.state = (state or "CO").upper()
        # Keys the live browser context. Stable per user so a login and its
        # MFA step find the same half-finished browser.
        self.session_key = session_key or f"dk:{email or 'anon'}"
        self._storage: Optional[dict] = storage_state
        # The browser state of the last login. Starting from it is what makes the
        # next one look like the same device; it is not a session until login
        # finishes, so ``token`` never reads it.
        self.device = device or storage_state
        # The logged-in browser, held for the sync that follows a login.
        self._live = None
        self._mfa_required = False
        self._authenticated_at: float = 0.0
        self._expires_at: float = 0.0
        self._exp_assumed = True

    # ------------------------------------------------------------------
    # Protocol surface (books.BookAuth)
    # ------------------------------------------------------------------

    @property
    def token(self) -> Optional[str]:
        """There is no bearer token; the session *is* the stored cookies.

        A short digest stands in so the API's ``if not auth.token`` checks
        mean "is this user logged in", which is the question they are really
        asking. Returning cookie values here would put a live credential in
        every status response.
        """
        if not self._storage:
            return None
        import hashlib, json

        blob = json.dumps(self._storage.get("cookies", []), sort_keys=True)
        return "dk_" + hashlib.sha256(blob.encode()).hexdigest()[:16]

    @property
    def is_expired(self) -> bool:
        if not self._storage:
            return True
        return time.time() > (self._expires_at - 300)

    @property
    def expires_in(self) -> int:
        return max(0, int(self._expires_at - time.time()))

    @property
    def expiry_assumed(self) -> bool:
        return self._exp_assumed

    @property
    def mfa_pending(self) -> bool:
        return self._mfa_required

    @property
    def can_relogin(self) -> bool:
        return bool(self.email and self.password)

    @property
    def can_refresh(self) -> bool:
        """Stored cookies can resume the session with no user input — the
        part that survives a restart, since the password never does."""
        return bool(self._storage)

    @property
    def can_renew(self) -> bool:
        return self.can_refresh or self.can_relogin

    # ------------------------------------------------------------------
    # Login
    # ------------------------------------------------------------------

    async def login(self) -> str:
        """Drive the real login form.

        Raises DraftKingsMFARequired with the browser still open when a code
        is wanted, DraftKingsBotBlocked when Akamai intervenes anyway, and
        DraftKingsAuthError for a refused credential or a page we could not
        read.
        """
        if not self.can_relogin:
            raise DraftKingsAuthError("Email and password are required")

        session = await _browser.open_session(
            self.session_key, storage_state=self.device
        )
        page = session.page
        self._watch(page)
        try:
            await page.goto(
                LOGIN_URL.format(state=self.state),
                wait_until="domcontentloaded",
                timeout=self._timeout(),
            )
            await self._raise_if_blocked(page)
            if self.device and await self._already_in(page):
                return await self._capture(page)

            await self._fill_first(page, _EMAIL_SELECTORS, self.email, "email")
            # Stepped flows hide the password until the email is submitted;
            # single-page ones show both at once. Try to fill directly and
            # only advance when there is nothing to fill.
            if not await self._try_fill(page, _PASSWORD_SELECTORS, self.password):
                await self._click_submit(page)
                await self._fill_first(
                    page, _PASSWORD_SELECTORS, self.password, "password"
                )
            await self._click_submit(page)

            return await self._settle(page)
        except DraftKingsAuthError:
            raise
        except Exception as e:
            await _browser.close_session(self.session_key)
            raise DraftKingsAuthError(f"DraftKings login failed: {e}") from e

    async def submit_mfa_code(self, code: str) -> str:
        """Finish a login DraftKings held for verification.

        The browser from ``login()`` is still open at the code prompt; if it
        was reaped for idleness the code is already expired anyway, so this
        says so rather than starting a login the user didn't ask for.
        """
        if not self._mfa_required:
            raise DraftKingsAuthError(
                "No pending verification — log in again to request a new code."
            )
        session = _browser.get_session(self.session_key)
        if session is None:
            self._mfa_required = False
            raise DraftKingsAuthError(
                "The verification window expired — log in again to get a new code."
            )
        page = session.page
        try:
            before = await self._read_error(page)
            await self._fill_code(page, code.strip())
            await self._click_verify(page)
            token = await self._settle_code(page, before)
            self._mfa_required = False
            return token
        except DraftKingsAuthError:
            raise
        except Exception as e:
            raise DraftKingsAuthError(f"Verification failed: {e}") from e

    async def ensure_token(self, force: bool = False) -> str:
        """A usable session, renewed when stale.

        Stored cookies are tried first because they need no user input; a
        credential re-login is the fallback and may re-trigger MFA, which is
        why it is not the first move.
        """
        if not force and not self.is_expired and self._storage:
            return self.token
        if self.can_relogin:
            return await self.login()
        if self._storage:
            # Nothing else to try — let the caller discover whether the
            # cookies still work rather than refusing pre-emptively.
            return self.token
        raise DraftKingsAuthError(
            "DraftKings session expired and can't be renewed — log in again."
        )

    # ------------------------------------------------------------------
    # Page helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _timeout() -> int:
        from ..config import settings

        return settings.draftkings_timeout_ms

    async def _settle(self, page) -> str:
        """Work out what the page became after a submit.

        Three outcomes matter and they are racing: a navigation away (success),
        a code prompt (MFA), or an error message. Polling for all three beats
        waiting on any one of them, because waiting on the wrong one turns a
        clear failure into a timeout.
        """
        deadline = time.time() + (self._timeout() / 1000)
        last_error = None
        while time.time() < deadline:
            await page.wait_for_timeout(500)

            if _SUCCESS_URL.match(page.url or ""):
                return await self._capture(page)

            await self._raise_if_blocked(page)

            if await self._mfa_visible(page):
                self._mfa_required = True
                if await self._has_code_field(page):
                    raise DraftKingsMFARequired(
                        "DraftKings sent a verification code. Enter it to finish "
                        "signing in."
                    )
                await self._log_page(page)
                raise DraftKingsMFARequired(
                    "DraftKings wants to confirm it's you, and isn't showing a box "
                    f"for a code. {await self._page_says(page)}"
                )

            found = await self._read_error(page)
            if found:
                last_error = found
                # An inline validation message can flash before the real
                # navigation, so don't fail on the first sight of one.
                if time.time() > deadline - 2:
                    break

        if last_error:
            raise DraftKingsAuthError(last_error)
        await self._log_page(page)
        # A session cookie can exist even when the SPA hasn't navigated yet.
        if await self._has_session_cookie(page):
            return await self._capture(page)
        raise DraftKingsAuthError(
            f"DraftKings didn't finish the login. {await self._page_says(page)} "
            "Wait a while before trying again: repeated attempts can lock an account."
        )

    async def _settle_code(self, page, before: Optional[str]) -> str:
        """Work out what became of a submitted code.

        The code prompt stays on screen while DraftKings checks it, so seeing
        it says nothing. Only leaving the page is success, and only a message
        that wasn't there ``before`` is a refusal.
        """
        deadline = time.time() + (self._timeout() / 1000)
        error_since = gone_since = None
        error = None
        while time.time() < deadline:
            await page.wait_for_timeout(500)
            if _SUCCESS_URL.match(page.url or ""):
                return await self._capture(page)
            await self._raise_if_blocked(page)
            found = await self._read_error(page)
            if found and found != before:
                error, error_since = found, error_since or time.time()
                # A message can flash up before the page moves on.
                if time.time() - error_since > 3:
                    break
            else:
                error = error_since = None
            # Accepted, but parked on a page that never moves on: a machine
            # without DraftKings' location plugin is offered the download.
            if found or await self._mfa_visible(page):
                gone_since = None
            else:
                gone_since = gone_since or time.time()
                if time.time() - gone_since > 5:
                    break

        if error:
            raise DraftKingsAuthError(error)
        if not await self._mfa_visible(page) and await self._has_session_cookie(page):
            return await self._capture(page)
        await self._log_page(page)
        raise DraftKingsAuthError(
            "DraftKings didn't finish signing in with that code. Check it and try "
            "again, or log in again for a new one."
        )

    @staticmethod
    async def _already_in(page) -> bool:
        """Did the login page wave us through on the cookies we brought?"""
        for _ in range(10):
            if _SUCCESS_URL.match(page.url or ""):
                return True
            for sel in _EMAIL_SELECTORS[:2]:
                if await page.locator(sel).first.is_visible():
                    return False
            await page.wait_for_timeout(500)
        return False

    async def _has_code_field(self, page) -> bool:
        for sel in _MFA_SELECTORS:
            try:
                if await page.locator(sel).first.is_visible():
                    return True
            except Exception:
                continue
        return await self._boxed_code_inputs(page) is not None

    @staticmethod
    async def _page_says(page) -> str:
        """The page's own words, for the person whose account it is."""
        try:
            text = " ".join((await page.inner_text("body", timeout=1000)).split())
        except Exception:
            return ""
        return f'Its page says: "{text[:300]}"' if text else ""

    @staticmethod
    async def _click_verify(page) -> None:
        button = page.get_by_role("button", name=_MFA_SUBMIT).first
        try:
            if await button.is_visible(timeout=1000) and await button.is_enabled():
                await button.click(timeout=3000)
                return
        except Exception:
            pass
        # No such button, or the form submitted itself on the last digit.
        try:
            await page.keyboard.press("Enter")
        except Exception:
            pass

    def _watch(self, page) -> None:
        """Note the DraftKings requests that fail during a login: a refusal, a
        rate limit and a dropped connection all look alike on its error page."""
        self._failed: list[str] = []

        def note(what, request) -> None:
            host, _, path = request.url.split("?")[0].split("//")[-1].partition("/")
            if host.endswith("draftkings.com") and len(self._failed) < 20:
                path = re.sub(r"\d{4,}", "#", path)[:80]
                self._failed.append(f"{what} {request.method} {host}/{path}")

        page.on("response", lambda r: r.status >= 400 and note(
            f"{r.status} ({r.headers.get('server', '?')})", r.request))
        page.on("requestfailed", lambda r: note(r.failure or "failed", r))

    async def _log_page(self, page) -> None:
        """What the page is made of, never what was typed into it."""
        try:
            shape = await page.evaluate(
                """() => ({
                    path: location.host + location.pathname,
                    buttons: [...document.querySelectorAll('button')]
                        .map(b => b.innerText.trim().slice(0, 40)).slice(0, 15),
                    inputs: [...document.querySelectorAll('input')]
                        .map(i => [i.type, i.name, i.id, i.maxLength].join('|')).slice(0, 15),
                    text: document.body.innerText.slice(0, 500),
                })"""
            )
            shape["text"] = re.sub(
                r"\d", "#", re.sub(r"\S+@\S+", "<email>", " ".join(shape["text"].split()))
            )
            logger.warning("draftkings: sign-in stuck on %s; failed requests %s; "
                           "started from saved cookies: %s",
                           shape, getattr(self, "_failed", []), bool(self.device))
        except Exception as e:
            logger.warning("draftkings: sign-in stuck, page unreadable: %s", e)

    async def _capture(self, page) -> str:
        """Save the session, and leave its browser open for the first sync.

        A copy of the cookies was not enough: My Bets opened from one came up
        signed out. The sync therefore reads bets in this same tab, and closes
        it; one nobody uses is reaped.
        """
        await self._land(page)
        self._authenticated_at = time.time()
        self.renewed(await page.context.storage_state())
        self._live = _browser.get_session(self.session_key)
        # Every login texts a code, so only the user may start one. Keeping the
        # password would let the daily sync do it at dawn.
        self.password = ""
        logger.info(
            "draftkings: login complete (cookies=%d, expiry_assumed=%s)",
            len(self._storage.get("cookies", [])), self._exp_assumed,
        )
        return self.token

    @staticmethod
    async def _land(page) -> None:
        """Let the login finish handing over to the sportsbook, which sets its
        own cookies after the login page has already been left."""
        try:
            for _ in range(30):
                if "//sportsbook." in (page.url or ""):
                    break
                await page.wait_for_timeout(500)
            logger.warning("draftkings: login landed on %s", (page.url or "").split("?")[0])
            await page.wait_for_load_state("load", timeout=10000)
            await page.wait_for_timeout(3000)
        except Exception as e:
            logger.warning("draftkings: landing page didn't settle: %s", type(e).__name__)

    def live_session(self):
        """The browser this login finished in, while it is still open."""
        if self._live is not None and _browser.get_session(self.session_key) is not self._live:
            self._live = None
        return self._live

    async def close_live(self) -> None:
        if self.live_session() is not None:
            await _browser.close_session(self.session_key)
        self._live = None

    def renewed(self, storage: dict) -> None:
        self._storage = self.device = storage
        self._expires_at, self._exp_assumed = _read_expiry(storage)

    def signed_out(self) -> None:
        """DraftKings ended the session early, whatever the cookies say."""
        self._expires_at = 0.0

    async def _raise_if_blocked(self, page) -> None:
        try:
            body = await page.inner_text("body", timeout=1000)
        except Exception:
            return
        if _REFUSED_MARKERS.search(body or ""):
            await self._log_page(page)
            self._mfa_required = False
            await _browser.close_session(self.session_key)
            raise DraftKingsBotBlocked(
                'DraftKings answered the login with its "Network Error" page, so '
                "no code was sent and you are not signed in. It is probably "
                "turning away automated logins. Don't keep retrying: repeated "
                "attempts can lock an account."
            )
        if _BOT_MARKERS.search(body or "") and len(body or "") < 2000:
            raise DraftKingsBotBlocked(
                "DraftKings' bot protection blocked the login even from a real "
                "browser. Retry shortly; if it persists the browser may need to "
                "run headed (DRAFTKINGS_HEADLESS=false)."
            )

    async def _mfa_visible(self, page) -> bool:
        for sel in _MFA_SELECTORS:
            try:
                if await page.locator(sel).first.is_visible(timeout=200):
                    return True
            except Exception:
                continue
        if await self._boxed_code_inputs(page):
            return True
        try:
            body = await page.inner_text("body", timeout=500)
        except Exception:
            return False
        return bool(_MFA_PAGE_MARKERS.search(body or ""))

    @staticmethod
    async def _boxed_code_inputs(page):
        """The six-single-character variant of the code input.

        Returns the locator when the page uses it, so the code can be typed
        one digit per box — filling the first box with all six characters
        silently drops five of them.
        """
        try:
            boxes = page.locator('input[maxlength="1"]')
            count = await boxes.count()
            if count >= 4 and await boxes.first.is_visible(timeout=200):
                return boxes
        except Exception:
            pass
        return None

    async def _fill_code(self, page, code: str) -> None:
        boxes = await self._boxed_code_inputs(page)
        if boxes is not None:
            count = await boxes.count()
            for i, ch in enumerate(code[:count]):
                await boxes.nth(i).fill(ch)
            return
        if not await self._try_fill(page, _MFA_SELECTORS, code):
            raise DraftKingsAuthError(
                "Couldn't find the verification code field on the page."
            )

    async def _fill_first(self, page, selectors, value: str, what: str) -> None:
        if not await self._try_fill(page, selectors, value):
            raise DraftKingsAuthError(
                f"Couldn't find the {what} field on DraftKings' login page — "
                "its markup has probably changed."
            )

    @staticmethod
    async def _try_fill(page, selectors, value: str) -> bool:
        for sel in selectors:
            try:
                field = page.locator(sel).first
                if await field.is_visible(timeout=1500):
                    await field.fill(value)
                    return True
            except Exception:
                continue
        return False

    @staticmethod
    async def _click_submit(page) -> None:
        for sel in _SUBMIT_SELECTORS:
            try:
                button = page.locator(sel).first
                if await button.is_visible(timeout=1000) and await button.is_enabled():
                    await button.click()
                    return
            except Exception:
                continue
        # Some flows have no button until the field validates; Enter works.
        await page.keyboard.press("Enter")

    @staticmethod
    async def _read_error(page) -> Optional[str]:
        for sel in _ERROR_SELECTORS:
            try:
                node = page.locator(sel).first
                if await node.is_visible(timeout=200):
                    text = (await node.inner_text()).strip()
                    if text and len(text) < 300:
                        return text
            except Exception:
                continue
        return None

    async def _has_session_cookie(self, page) -> bool:
        """Has this login set a session cookie? The ones carried over from the
        last login are there from the start and prove nothing."""
        try:
            cookies = await page.context.cookies()
        except Exception:
            return False
        brought = {
            (c.get("name"), c.get("value"))
            for c in (self.device or {}).get("cookies") or []
        }
        return any(
            _is_session_cookie(c.get("name", ""))
            and (c.get("name"), c.get("value")) not in brought
            for c in cookies
        )

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def to_state(self) -> dict:
        """Persisted between restarts. No password, same rule as FanDuel."""
        return {
            "email": self.email,
            "state": self.state,
            "session_key": self.session_key,
            "storage_state": self._storage,
            "authenticated_at": self._authenticated_at,
            "expires_at": self._expires_at,
            "exp_assumed": self._exp_assumed,
        }

    @classmethod
    def from_state(cls, state: dict, password: str = "") -> "DraftKingsAuth":
        auth = cls(
            state.get("email", ""),
            password,
            state=state.get("state") or "CO",
            session_key=state.get("session_key"),
            storage_state=state.get("storage_state"),
        )
        auth._authenticated_at = state.get("authenticated_at", 0) or 0
        auth._expires_at = state.get("expires_at", 0) or 0
        auth._exp_assumed = bool(state.get("exp_assumed", True))
        return auth

    @property
    def storage_state(self) -> Optional[dict]:
        """The cookies the client needs to make authenticated requests."""
        return self._storage


def _is_session_cookie(name: str) -> bool:
    """Does this cookie look like the one that carries the login?

    Matched by shape rather than an exact name: DraftKings has used several,
    and the Akamai cookies that ride alongside must not be mistaken for one.
    """
    lowered = name.lower()
    if lowered.startswith(("_abck", "bm_", "ak_")):
        return False
    return any(k in lowered for k in ("session", "auth", "token", "dkid", "sid"))


def _read_expiry(storage: Optional[dict]) -> tuple[float, bool]:
    """When the session dies, and whether that is known or assumed.

    The longest-lived session-ish cookie is the best available proxy for a JWT
    exp claim. When none carries an expiry — a pure session cookie has none —
    a day is assumed and flagged, so the UI never states a countdown as fact.
    """
    cookies = (storage or {}).get("cookies") or []
    expiries = [
        c["expires"] for c in cookies
        if _is_session_cookie(c.get("name", ""))
        and isinstance(c.get("expires"), (int, float))
        and c["expires"] > 0
    ]
    if expiries:
        return float(max(expiries)), False
    return time.time() + 86400, True
