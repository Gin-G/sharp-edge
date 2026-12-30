"""Google sign-in, and that one account cannot see or touch another's data."""

import asyncio
import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from sharp_edge import api, google_auth
from sharp_edge.config import settings
from sharp_edge.db.sqlite import SQLiteDatabase

LEG = {"player": "A", "key": "a", "market": "receiving_yards", "line": 19.5,
       "threshold": 20, "side": "OVER", "odds": -150}
TICKET = {"season": 2026, "week": 8, "label": "T", "american": 101, "stake": 1.0,
          "legs": [LEG]}


def _bet(bet_id):
    blank = ("closing_line", "ev", "sport", "league", "bet_info", "legs", "tags",
             "source", "raw_json")
    return {**dict.fromkeys(blank), "leg_count": 1, "bet_id": bet_id, "sportsbook": "Fanduel Sportsbook", "bet_type": "straight",
            "status": "SETTLED_WIN", "odds": 2.0, "stake": 1.0, "profit": 1.0,
            "time_placed": "2026-10-01T00:00:00", "time_settled": "2026-10-01T03:00:00"}


@pytest.fixture
def db(tmp_path, monkeypatch):
    from sharp_edge.nfl import tracking
    loop = asyncio.new_event_loop()
    database = SQLiteDatabase(str(tmp_path / "t.db"))
    loop.run_until_complete(database.connect())
    monkeypatch.setattr(api, "_db", database)
    monkeypatch.setattr(api, "_auth", {})
    tracking.configure(database)
    database.run = loop.run_until_complete
    yield database
    tracking.configure(None)
    loop.run_until_complete(database.close())
    loop.close()


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "cid")
    monkeypatch.setattr(settings, "google_client_secret", "csecret")
    monkeypatch.setattr(settings, "frontend_url", "https://app.test")


def _sign_in(monkeypatch, sub, email="x@example.com", next="/calendar", **override):
    client = TestClient(api.app, follow_redirects=False)
    res = client.get("/auth/google/login", params={"next": next})
    assert res.status_code == 302
    q = {k: v[0] for k, v in parse_qs(urlparse(res.headers["location"]).query).items()}
    claims = {"iss": "https://accounts.google.com", "aud": "cid", "sub": sub,
              "exp": time.time() + 600, "nonce": q["nonce"], "email": email,
              "email_verified": True, "name": sub, **override}

    async def exchange(code, verifier):
        return jwt.encode(claims, "k" * 32, algorithm="HS256")

    monkeypatch.setattr(google_auth, "_exchange", exchange)
    res = client.get("/auth/google/callback", params={"state": q["state"], "code": "c"})
    return client, res


def test_personal_routes_need_an_account_and_boards_do_not(db, google):
    client = TestClient(api.app)
    for path in ("/bets/stats", "/bets/calendar", "/bets/insights", "/books",
                 "/auth/fanduel/status", "/nfl/placed"):
        assert client.get(path).status_code == 401, path
    assert client.post("/bets/history", json={}).status_code == 401
    assert client.post("/nfl/placed", json=TICKET).status_code == 401
    assert client.get("/nfl/recommendations").status_code == 200
    assert client.get("/nfl/track-record").status_code == 200
    assert client.get("/me").json() == {
        "google_enabled": True, "user": None, "is_owner": False}


def test_an_old_anonymous_cookie_is_not_an_account(db, monkeypatch):
    client = TestClient(api.app)
    assert client.get("/bets/stats").status_code == 200  # mints an anonymous uid
    monkeypatch.setattr(settings, "google_client_id", "cid")
    monkeypatch.setattr(settings, "google_client_secret", "csecret")
    assert client.get("/bets/stats").status_code == 401


def test_sign_in_then_out(db, google, monkeypatch):
    client, res = _sign_in(monkeypatch, "1", email="a@example.com")
    assert res.headers["location"] == "https://app.test/calendar"
    assert client.get("/me").json()["user"]["email"] == "a@example.com"
    assert client.get("/bets/stats").status_code == 200
    # Leaving FanDuel is not leaving Sharp Edge.
    client.post("/auth/fanduel/logout")
    assert client.get("/bets/stats").status_code == 200
    client.post("/signout")
    assert client.get("/bets/stats").status_code == 401


def test_accounts_are_isolated(db, google, monkeypatch):
    a, _ = _sign_in(monkeypatch, "1")
    b, _ = _sign_in(monkeypatch, "2")
    db.run(db.upsert_bet("google:1", _bet("b1")))
    assert a.post("/bets/history", json={}).json()["count"] == 1
    assert b.post("/bets/history", json={}).json()["count"] == 0

    bet_id = a.post("/nfl/placed", json=TICKET).json()["id"]
    assert b.get("/nfl/placed").json()["bets"] == []
    assert b.patch(f"/nfl/placed/{bet_id}", json={"stake": 9}).status_code == 404
    assert b.delete(f"/nfl/placed/{bet_id}").status_code == 404
    (mine,) = a.get("/nfl/placed").json()["bets"]
    assert mine["stake"] == 1.0
    # Settlement still sees everyone's.
    assert len(db.run(db.list_nfl_placed_bets())) == 1
    assert a.delete(f"/nfl/placed/{bet_id}").status_code == 200


@pytest.mark.parametrize("override", [
    {"aud": "someone-else"}, {"iss": "https://evil.test"}, {"nonce": "wrong"},
    {"exp": 1},
])
def test_a_bad_id_token_does_not_sign_in(db, google, monkeypatch, override):
    client, res = _sign_in(monkeypatch, "1", **override)
    assert res.headers["location"] == "https://app.test/?signin=failed"
    assert client.get("/bets/stats").status_code == 401


def test_a_callback_nobody_started_is_refused(db, google):
    client = TestClient(api.app, follow_redirects=False)
    for params in ({"state": "x", "code": "c"}, {}, {"error": "access_denied"}):
        res = client.get("/auth/google/callback", params=params)
        assert res.headers["location"].endswith("?signin=failed")
    client.get("/auth/google/login")
    res = client.get("/auth/google/callback", params={"state": "forged", "code": "c"})
    assert res.headers["location"].endswith("?signin=failed")


@pytest.mark.parametrize("path", [
    None, "", "https://evil.test", "//evil.test", "/\\evil.test", "/\t/evil.test"])
def test_next_never_leaves_the_site(path):
    assert google_auth.safe_next(path) == "/"


def _seed_legacy(db):
    for uid, ids in (("new", ["1", "2"]), ("old", ["2", "3"]), ("stranger", ["4"])):
        for i in ids:
            db.run(db.upsert_bet(uid, _bet(i)))
    db.run(db.set_sync_state("new", "fanduel_session", "fresh"))
    db.run(db.set_sync_state("old", "fanduel_session", "stale"))
    db.run(db.insert_nfl_placed_bet("", {
        "season": 2026, "week": 8, "legs": "[]", "leg_count": 1, "stake": 1.0}))


def test_owner_inherits_the_data_recorded_before_accounts(db, google, monkeypatch):
    monkeypatch.setattr(settings, "owner_email", "Me@Example.com")
    monkeypatch.setattr(settings, "owner_legacy_uids", "new, old")
    _seed_legacy(db)

    other, _ = _sign_in(monkeypatch, "2", email="you@example.com")
    assert other.get("/nfl/placed").json()["bets"] == []
    # Claiming someone's address is not enough; Google has to have verified it.
    _sign_in(monkeypatch, "3", email="me@example.com", email_verified=False)
    assert db.run(db.query_bets("google:3")) == []

    for _ in range(2):  # and again: signing in twice changes nothing
        owner, _ = _sign_in(monkeypatch, "1", email="me@example.com")
        assert {b["bet_id"] for b in db.run(db.query_bets("google:1"))} == {"1", "2", "3"}
    assert db.run(db.get_sync_state("google:1", "fanduel_session")) == "fresh"
    assert len(owner.get("/nfl/placed").json()["bets"]) == 1
    assert len(db.run(db.query_bets("stranger"))) == 1


MAINTENANCE = ["/nfl/settle", "/nfl/picks/purge-late", "/nfl/games/settle",
               "/picks/resolve", "/picks/regenerate-today", "/picks/reresolve-voids",
               "/picks/backfill"]


@pytest.fixture
def maintenance_stubbed(monkeypatch):
    """Let the gate be tested without running the jobs behind it."""
    gate = api.require_maintenance

    def passed(request: Request):
        gate(request)
        raise HTTPException(418)

    monkeypatch.setitem(api.app.dependency_overrides, gate, passed)


def test_maintenance_is_for_the_owner_and_the_cronjobs(
        db, google, monkeypatch, maintenance_stubbed):
    monkeypatch.setattr(settings, "owner_email", "me@example.com")
    monkeypatch.setattr(settings, "internal_host", "sharp-edge-backend:8000")
    anyone = TestClient(api.app)
    other, _ = _sign_in(monkeypatch, "2", email="you@example.com")
    owner, _ = _sign_in(monkeypatch, "1", email="me@example.com")
    body = {"start": "2026-04-01"}
    for path in MAINTENANCE:
        assert anyone.post(path, json=body).status_code == 403, path
        assert other.post(path, json=body).status_code == 403, path
        assert owner.post(path, json=body).status_code == 418, path
        assert anyone.post(path, json=body, headers={
            "host": "sharp-edge-backend:8000"}).status_code == 418, path
        # A forwarded host is the caller's word, not the ingress's.
        assert anyone.post(path, json=body, headers={
            "x-forwarded-host": "sharp-edge-backend:8000"}).status_code == 403, path
    assert [c.get("/me").json()["is_owner"] for c in (anyone, other, owner)] == [
        False, False, True]
    assert other.post("/bets/import", json={"csv_path": "/etc/passwd"}).status_code == 403


def test_no_owner_configured_means_nobody_is(db, google, monkeypatch):
    client, _ = _sign_in(monkeypatch, "1", email=None)
    assert client.post("/nfl/settle").status_code == 403
    # Not a write, but every miss spends the month's Odds API credits.
    for path in ("/odds/books?force=true", "/odds/props"):
        assert client.get(path).status_code == 403, path
    # Anyone may read what was last checked; only the owner may check.
    assert client.post("/odds/picks?sport=nba").status_code == 403
    assert client.get("/odds/picks?sport=nba").json()["can_check"] is False
    assert client.get("/odds/picks?sport=cricket").status_code == 404


def test_maintenance_stays_open_without_google(maintenance_stubbed):
    assert TestClient(api.app).post("/nfl/settle").status_code == 418


def test_another_projects_google_client_is_ignored(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "other")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "other")
    assert not type(settings)(_env_file=None).google_enabled
    monkeypatch.setenv("SHARP_EDGE_GOOGLE_CLIENT_ID", "ours")
    monkeypatch.setenv("SHARP_EDGE_GOOGLE_CLIENT_SECRET", "ours")
    assert type(settings)(_env_file=None).google_client_id == "ours"


def test_google_sign_in_refuses_the_public_session_secret(google):
    with pytest.raises(RuntimeError, match="SESSION_SECRET"), TestClient(api.app):
        pass


def test_scheduled_sync_covers_every_account_and_only_accounts(db, google, monkeypatch):
    import json
    monkeypatch.setattr(settings, "internal_host", "backend:8000")
    synced = []

    class Auth:
        def __init__(self, state):
            self.token, self.can_renew, self.name = "t", state["renew"], state["name"]

        async def ensure_token(self, force=False):
            if self.name == "broken":
                raise RuntimeError("login refused")
            return "t"

        def to_state(self):
            return {"renew": self.can_renew, "name": self.name}

    class Client:
        def __init__(self, name):
            self.name = name

        async def fetch_all_settled_bets(self):
            return [f"{self.name}-1", f"{self.name}-2"]

        def normalize_bet(self, raw):
            synced.append(raw)
            return _bet(raw)

        async def close(self):
            pass

    from dataclasses import replace
    from sharp_edge import books
    monkeypatch.setattr(books, "BOOKS", {"fanduel": replace(
        books.BOOKS["fanduel"], state_factory=Auth,
        client_factory=lambda token, auth: Client(auth.name))})
    for uid, name, renew in (("google:1", "one", True), ("google:2", "broken", True),
                             ("google:3", "three", True), ("google:4", "expired", False),
                             ("oldbrowser", "legacy", True)):
        db.run(db.set_sync_state(uid, "fanduel_session",
                                 json.dumps({"name": name, "renew": renew})))
    db.run(db.set_sync_state("google:5", "fanduel_session", ""))      # logged out

    client = TestClient(api.app)
    assert client.post("/bets/sync-all").status_code == 403
    res = client.post("/bets/sync-all", headers={"host": "backend:8000"})
    assert res.json() == {"synced": 2, "failed": 1, "skipped": 1, "bets": 4}
    assert synced == ["one-1", "one-2", "three-1", "three-2"]
    assert {b["bet_id"] for b in db.run(db.query_bets("google:3"))} == {"three-1", "three-2"}
    assert db.run(db.query_bets("oldbrowser")) == []


def test_nba_board_is_public_and_settling_is_not(db, google, monkeypatch):
    from sharp_edge.nba import screen
    monkeypatch.setattr(screen, "warm_async", lambda force=False: None)
    monkeypatch.setattr(screen, "get_cached", lambda: screen.Board(day="2026-12-23"))
    client = TestClient(api.app)
    assert client.get("/nba/screen").json()["picks"] == []
    assert client.get("/nba/track-record").status_code == 200
    assert client.post("/nba/settle").status_code == 403
