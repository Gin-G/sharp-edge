"""The DraftKings adapter: session state, payload walking, normalisation.

Nothing here launches a browser or touches the network. The Playwright-driven
paths are exercised against fakes; what is tested is the logic that decides
what a page became and what a payload meant, which is where the bugs live.
"""

import json
import time
from types import SimpleNamespace

import pytest

from sharp_edge.books import BOOKS
from sharp_edge.draftkings import client as dk_client
from sharp_edge.draftkings.auth import (
    DraftKingsAuth,
    DraftKingsAuthError,
    DraftKingsBotBlocked,
    _is_session_cookie,
    _read_expiry,
)


# --------------------------------------------------------------------------
# Session state
# --------------------------------------------------------------------------

def _storage(cookies):
    return {"cookies": cookies, "origins": []}


def test_a_fresh_auth_is_not_authenticated():
    auth = DraftKingsAuth("a@b.c", "pw")
    assert auth.token is None
    assert auth.is_expired
    assert not auth.can_refresh
    # Credentials are in memory, so it can still get a session.
    assert auth.can_renew


def test_token_is_a_digest_not_a_credential():
    """Status responses must not leak live cookies, but 'is this user logged
    in' still has to be answerable."""
    auth = DraftKingsAuth("a@b.c", "pw")
    auth._storage = _storage([{"name": "dksession", "value": "SECRET-VALUE"}])
    token = auth.token
    assert token and token.startswith("dk_")
    assert "SECRET-VALUE" not in token


def test_the_same_cookies_give_a_stable_token():
    a, b = DraftKingsAuth("x", ""), DraftKingsAuth("x", "")
    cookies = _storage([{"name": "dksession", "value": "v"}])
    a._storage, b._storage = cookies, dict(cookies)
    assert a.token == b.token


def test_stored_cookies_are_what_survives_a_restart():
    """can_refresh is the honest answer to 'will this still work after a
    redeploy' — the password is never persisted."""
    auth = DraftKingsAuth("a@b.c", "pw")
    auth._storage = _storage([{"name": "dksession", "value": "v"}])
    revived = DraftKingsAuth.from_state(auth.to_state())
    assert revived.can_refresh
    assert not revived.can_relogin       # no password came across
    assert revived.token == auth.token


def test_to_state_never_carries_the_password():
    state = DraftKingsAuth("a@b.c", "hunter2").to_state()
    assert "hunter2" not in json.dumps(state)


def test_expiry_is_read_from_the_longest_lived_session_cookie():
    soon, later = time.time() + 3600, time.time() + 86400
    expires_at, assumed = _read_expiry(_storage([
        {"name": "dksession", "expires": soon},
        {"name": "dk_auth_token", "expires": later},
    ]))
    assert expires_at == pytest.approx(later)
    assert not assumed


def test_expiry_is_flagged_assumed_when_no_cookie_carries_one():
    """A pure session cookie has no expiry, so the countdown is a guess and
    the UI must be told not to state it as fact."""
    _, assumed = _read_expiry(_storage([{"name": "dksession", "value": "v"}]))
    assert assumed


def test_akamai_cookies_are_not_mistaken_for_the_session():
    """_abck and bm_sz ride along on every response; treating one as the
    login would make a blocked request look authenticated."""
    assert not _is_session_cookie("_abck")
    assert not _is_session_cookie("bm_sz")
    assert not _is_session_cookie("ak_bmsc")
    assert _is_session_cookie("dksession")
    assert _is_session_cookie("dk_auth_token")


def test_expiry_ignores_akamai_cookies_even_when_long_lived():
    """_abck is set a year out; reading it as the session expiry would keep
    reporting a valid login long after it died."""
    _, assumed = _read_expiry(_storage([
        {"name": "_abck", "expires": time.time() + 31536000},
    ]))
    assert assumed


@pytest.mark.asyncio
async def test_mfa_code_without_a_pending_login_is_refused():
    with pytest.raises(DraftKingsAuthError, match="No pending verification"):
        await DraftKingsAuth("a@b.c", "pw").submit_mfa_code("123456")


@pytest.mark.asyncio
async def test_mfa_after_the_browser_was_reaped_says_so():
    """The context is gone, so the code is stale — say that rather than
    silently starting a login the user didn't ask for."""
    auth = DraftKingsAuth("a@b.c", "pw", session_key="dk:gone")
    auth._mfa_required = True
    with pytest.raises(DraftKingsAuthError, match="expired"):
        await auth.submit_mfa_code("123456")


@pytest.mark.asyncio
async def test_login_without_credentials_fails_before_launching_anything():
    with pytest.raises(DraftKingsAuthError, match="required"):
        await DraftKingsAuth("", "").login()


# --------------------------------------------------------------------------
# Payload walking — the endpoint is discovered, so the shape is unknown
# --------------------------------------------------------------------------

def _bet(**over):
    base = {"betId": "1", "stake": 10.0, "status": "Won", "payout": 25.0}
    base.update(over)
    return base


def test_harvest_finds_bets_however_they_are_nested():
    payload = {"data": {"page": {"results": [_bet(betId="a"), _bet(betId="b")]}}}
    found = dk_client._harvest_bets(payload)
    assert {b["betId"] for b in found} == {"a", "b"}


def test_harvest_does_not_mistake_legs_for_bets():
    """A leg sits inside a bet; counting both would double the history."""
    payload = {"bets": [{
        "betId": "a", "stake": 10.0, "status": "Won",
        "legs": [{"id": "leg1", "selectionName": "x"}],
    }]}
    found = dk_client._harvest_bets(payload)
    assert len(found) == 1
    assert found[0]["betId"] == "a"


def test_harvest_ignores_objects_that_are_not_bets():
    payload = {"user": {"id": "u1", "name": "x"}, "config": {"id": "c"}}
    assert dk_client._harvest_bets(payload) == []


def test_dedupe_keeps_one_row_per_bet():
    """Scrolling refetches overlapping windows, so the same bet arrives more
    than once."""
    out = dk_client._dedupe([_bet(betId="a"), _bet(betId="a"), _bet(betId="b")])
    assert [b["betId"] for b in out] == ["a", "b"]


@pytest.mark.parametrize("names,expected", [
    ({"betId": "x"}, "x"),
    ({"bet_id": "x"}, "x"),
    ({"BetID": "x"}, "x"),
])
def test_first_is_case_and_underscore_insensitive(names, expected):
    assert dk_client._first(names, "betId") == expected


def test_first_skips_empty_values():
    assert dk_client._first({"a": "", "b": None, "c": "v"}, "a", "b", "c") == "v"


# --------------------------------------------------------------------------
# Normalisation
# --------------------------------------------------------------------------

def _norm(raw):
    return dk_client.DraftKingsClient().normalize_bet(raw)


def test_a_win_records_profit_not_payout():
    """DraftKings' payout includes the stake back; recording it as profit
    would overstate every winning bet by its own stake."""
    row = _norm(_bet(stake=10.0, payout=25.0, status="Won"))
    assert row["status"] == "SETTLED_WIN"
    assert row["profit"] == 15.0


def test_a_loss_is_the_stake_back_out():
    row = _norm(_bet(stake=10.0, payout=0, status="Lost"))
    assert row["status"] == "SETTLED_LOSS"
    assert row["profit"] == -10.0


def test_a_push_settles_flat():
    row = _norm(_bet(stake=10.0, status="Push"))
    assert row["status"] == "VOID"
    assert row["profit"] == 0.0


def test_leg_count_decides_the_bet_type_when_nothing_declares_it():
    assert _norm(_bet())["bet_type"] == "straight"
    multi = _bet(legs=[{"selectionName": "a"}, {"selectionName": "b"}])
    assert _norm(multi)["bet_type"] == "parlay"


def test_a_declared_type_wins_over_the_leg_count():
    row = _norm(_bet(betType="Parlay", legs=[{"selectionName": "a"}]))
    assert row["bet_type"] == "parlay"


def test_legs_are_flattened_and_the_league_mapped():
    row = _norm(_bet(legs=[
        {"selectionName": "Aaron Judge", "marketName": "To Record A Hit",
         "eventName": "NYY @ BOS", "league": "MLB", "americanOdds": -150},
    ]))
    assert row["leg_count"] == 1
    assert row["league"] == "MLB"
    assert row["sport"] == "Baseball"
    assert "Aaron Judge" in row["bet_info"]
    assert json.loads(row["legs"])[0]["odds_american"] == -150.0


def test_the_raw_payload_is_always_kept():
    """The field mapping is a best guess against an uncaptured shape, so a
    wrong guess must cost a column rather than the row."""
    raw = _bet(somethingUnmapped={"a": 1})
    row = _norm(raw)
    assert json.loads(row["raw_json"])["somethingUnmapped"] == {"a": 1}
    assert row["source"] == "draftkings"
    assert row["sportsbook"] == "DraftKings"


def test_money_survives_string_formatting():
    assert dk_client._to_num("$1,250.50") == 1250.5
    assert dk_client._to_num("+150") == 150.0
    assert dk_client._to_num(None) is None
    assert dk_client._to_num("not a number") is None


def test_an_unrecognised_status_is_passed_through_not_swallowed():
    row = _norm(_bet(status="SomeNewStatus"))
    assert row["status"] == "SOMENEWSTATUS"


# --------------------------------------------------------------------------
# Registry wiring
# --------------------------------------------------------------------------

def test_the_registry_builds_a_draftkings_auth():
    auth = BOOKS["draftkings"].auth_factory("a@b.c", "pw", None)
    assert isinstance(auth, DraftKingsAuth)
    assert auth.can_relogin


def test_a_relogin_reuses_the_prior_browser_slot():
    """A new session key per login would orphan the previous context."""
    first = BOOKS["draftkings"].auth_factory("a@b.c", "pw", None)
    second = BOOKS["draftkings"].auth_factory("a@b.c", "pw", first)
    assert second.session_key == first.session_key


def test_the_client_is_built_from_the_stored_cookies_not_the_token():
    auth = DraftKingsAuth("a@b.c", "pw")
    auth._storage = _storage([{"name": "dksession", "value": "v"}])
    built = BOOKS["draftkings"].client_factory(auth.token, auth)
    assert built._storage == auth.storage_state


# ---------------------------------------------------------------- the code step

class _Page:
    """A page that changes as time passes: ``frames`` is (url, error, prompt)."""

    def __init__(self, *frames):
        self.frames, self.i = frames, 0

    @property
    def url(self):
        return self.frames[min(self.i, len(self.frames) - 1)][0]

    async def wait_for_timeout(self, ms):
        self.i += 1


CODE = "https://myaccount.draftkings.com/auth/login"
HOME = "https://sportsbook.draftkings.com/"


def _code_step(monkeypatch, page, before=None, timeout_ms=45000, step=0.5):
    from sharp_edge.draftkings import auth as mod
    clock = [1000.0]

    async def wait(ms, inner=page.wait_for_timeout):
        clock[0] += step
        await inner(ms)
    page.wait_for_timeout = wait
    monkeypatch.setattr(mod.time, "time", lambda: clock[0])
    a = DraftKingsAuth("a@b.c", "pw")

    def now():
        return page.frames[min(page.i, len(page.frames) - 1)]

    async def nothing(*_):
        return None

    async def captured(_):
        return "tok"
    async def error(_):
        return now()[1]
    async def prompt(_):
        return now()[2]
    async def cookie(_):
        return True                     # the login page sets one before anyone signs in
    monkeypatch.setattr(a, "_timeout", lambda: timeout_ms)
    monkeypatch.setattr(a, "_raise_if_blocked", nothing)
    monkeypatch.setattr(a, "_log_page", nothing)
    monkeypatch.setattr(a, "_capture", captured)
    monkeypatch.setattr(a, "_read_error", error)
    monkeypatch.setattr(a, "_mfa_visible", prompt)
    monkeypatch.setattr(a, "_has_session_cookie", cookie)
    return a._settle_code(page, before)


@pytest.mark.asyncio
async def test_a_code_still_being_checked_is_not_a_new_challenge(monkeypatch):
    """The prompt stays up for a few seconds after the code is submitted."""
    page = _Page(*[(CODE, None, True)] * 8, (HOME, None, False))
    assert await _code_step(monkeypatch, page) == "tok"


@pytest.mark.asyncio
async def test_a_refused_code_gives_draftkings_reason_quickly(monkeypatch):
    page = _Page((CODE, None, True), (CODE, "That code is incorrect", True))
    with pytest.raises(DraftKingsAuthError, match="incorrect"):
        await _code_step(monkeypatch, page)
    assert page.i < 12


@pytest.mark.asyncio
async def test_a_notice_already_on_the_page_is_not_a_refusal(monkeypatch):
    page = _Page(*[(CODE, "We sent a code", True)] * 12, (HOME, None, False))
    assert await _code_step(monkeypatch, page, before="We sent a code") == "tok"


@pytest.mark.asyncio
async def test_a_prompt_that_never_clears_is_not_a_login(monkeypatch):
    with pytest.raises(DraftKingsAuthError, match="didn't finish"):
        await _code_step(monkeypatch, _Page((CODE, None, True)))


def test_a_payload_shape_carries_no_values():
    from sharp_edge.draftkings.client import _shape
    assert _shape({"bets": [{"id": "secret", "stake": 5}]}) == {
        "bets": [{"id": "str", "stake": "int"}]}


# ---------------------------------------------------------------- the bets socket

SOCKET_REPLY = {"initial": {
    "nextToDate": "2026-11-01T00:00:00Z",
    "events": {"77": {"eventDisplayName": "UTA Mammoth @ LA Kings", "sportId": "8"}},
    "bets": [
        {"betId": "DK1", "type": "Parlay", "status": "Settled", "settlementStatus": "Won",
         "displayOdds": "+200", "stake": 10, "potentialReturns": 45, "returns": 30,
         "numberOfSelections": 2, "placementDate": "2026-11-08T18:00:00.000Z",
         "settlementDate": "2026-11-08T23:00:00.000Z",
         "selections": [
             {"eventId": "77", "selectionDisplayName": "UTA Mammoth",
              "marketDisplayName": "Moneyline", "displayOdds": "\u2212105",
              "settlementStatus": "Won"},
             {"eventId": "99", "selectionDisplayName": "Over 5.5",
              "marketDisplayName": "Total", "displayOdds": "+100", "settlementStatus": "Won"}]},
        {"betId": "DK2", "type": "Single", "status": "Settled", "settlementStatus": "Lost",
         "displayOdds": "\u2212110", "stake": 5, "potentialReturns": 9.55, "returns": 0,
         "placementDate": "2026-11-07T18:00:00.000Z", "selections": []}]}}


def test_a_socket_reply_becomes_rows():
    won, lost = (_norm(b) for b in dk_client._bets_in(SOCKET_REPLY))
    # Paid what it returned, not what the slip once promised.
    assert (won["status"], won["profit"], won["odds"]) == ("SETTLED_WIN", 20.0, 3.0)
    assert (won["bet_type"], won["leg_count"]) == ("parlay", 2)
    assert (won["time_placed"], won["time_settled"]) == (
        "2026-11-08T18:00:00.000Z", "2026-11-08T23:00:00.000Z")
    leg, other = json.loads(won["legs"])
    assert (leg["event"], leg["selection"], leg["market"], leg["odds_american"],
            leg["result"]) == ("UTA Mammoth @ LA Kings", "UTA Mammoth", "Moneyline", -105.0, "Won")
    assert won["sport"] == "Ice Hockey"
    assert other["event"] == ""
    assert (lost["status"], lost["profit"], lost["bet_type"]) == ("SETTLED_LOSS", -5.0, "straight")


class _SocketPage:
    labels = ["Balance $12.50", "Settled"]
    url = "https://sportsbook.draftkings.com/mybets"

    def __init__(self, total, honours_skip=True, opens=True):
        self.total, self.honours_skip, self.opens, self.asked = total, honours_skip, opens, []

    async def goto(self, *a, **k):
        pass

    async def wait_for_timeout(self, ms):
        pass

    async def evaluate(self, script, arg=None):
        if arg is None and 'querySelectorAll' in script:
            return self.labels
        if arg is None:
            return self.opens
        page = arg[0]["betsRequest"]["pagination"]
        self.asked.append(page["skip"])
        start = page["skip"] if self.honours_skip else 0
        ids = range(self.total)[start:start + page["count"]]
        return {"id": arg[1], "result": {"initial": {"bets": [{"betId": str(i)} for i in ids]}}}


async def _sync(monkeypatch, page, auth=None):
    c = dk_client.DraftKingsClient(auth=auth)

    async def opened():
        return SimpleNamespace(page=page)
    monkeypatch.setattr(c, "_open", opened)
    return await c.fetch_all_settled_bets()


@pytest.mark.asyncio
async def test_sync_pages_to_the_end(monkeypatch):
    page = _SocketPage(230)
    assert len(await _sync(monkeypatch, page)) == 230
    assert page.asked == [0, 100, 200]


@pytest.mark.asyncio
async def test_sync_stops_if_paging_is_ignored(monkeypatch):
    page = _SocketPage(230, honours_skip=False)
    assert len(await _sync(monkeypatch, page)) == 100
    assert page.asked == [0, 100]


@pytest.mark.asyncio
async def test_sync_that_cannot_read_bets_says_so_rather_than_none(monkeypatch):
    with pytest.raises(DraftKingsAuthError, match="didn't load"):
        await _sync(monkeypatch, _SocketPage(5, opens=False))
    page = _SocketPage(5)
    page.url = "https://myaccount.draftkings.com/auth/login"
    with pytest.raises(DraftKingsAuthError, match="log in|Log in|login again"):
        await _sync(monkeypatch, page)
    assert await _sync(monkeypatch, _SocketPage(0)) == []       # a truly empty account


@pytest.mark.asyncio
async def test_calendar_by_book(tmp_path):
    from sharp_edge.db.sqlite import SQLiteDatabase
    db = SQLiteDatabase(str(tmp_path / "t.db"))
    await db.connect()
    won = _norm(dk_client._bets_in(SOCKET_REPLY)[0])
    await db.upsert_bet("u", won)
    await db.upsert_bet("u", {**won, "bet_id": "F", "sportsbook": "Fanduel Sportsbook"})
    split = await db.get_calendar_data("u", by_book=True)
    assert [(r["sportsbook"], r["net_profit"]) for r in split] == [
        ("DraftKings", 20.0), ("Fanduel Sportsbook", 20.0)]
    [whole] = await db.get_calendar_data("u")
    assert whole["net_profit"] == 40.0
    await db.close()


@pytest.mark.asyncio
async def test_a_signed_out_bets_page_asks_for_a_login(monkeypatch):
    page = _SocketPage(5, opens=False)
    page.labels = ["DraftKings\nSportsbook", "Sign Up or Log In"]
    auth = DraftKingsAuth("a@b.c", "")
    auth.renewed(_storage([{"name": "session", "value": "x", "expires": time.time() + 9e5}]))
    assert not auth.is_expired
    with pytest.raises(DraftKingsAuthError, match="no longer recognises"):
        await _sync(monkeypatch, page, auth)
    assert auth.is_expired              # and Settings says so
    assert DraftKingsAuth.from_state(auth.to_state()).is_expired


@pytest.mark.asyncio
async def test_the_failure_log_holds_no_token_or_amount(monkeypatch, caplog):
    c = dk_client.DraftKingsClient()
    c._note("socket", "wss://gateway.x.dkapis.com/dkusco/ws?format=json&jwt=SECRET")
    c._note("200", "https://api.draftkings.com/account/v1/12345678/x?t=SECRET")
    assert c._trail == ["socket wss://gateway.x.dkapis.com/dkusco/ws",
                        "200 https://api.draftkings.com/account/v1/#/x"]
    with pytest.raises(DraftKingsAuthError):
        await _sync(monkeypatch, _SocketPage(5, opens=False))
    assert "Balance $##.##" in caplog.text and "12.50" not in caplog.text


@pytest.mark.asyncio
async def test_a_sync_saves_the_cookies_draftkings_renewed(monkeypatch):
    fresh = _storage([{"name": "session", "value": "new", "expires": time.time() + 9e5}])
    page = _SocketPage(3)

    async def state():
        return fresh
    page.context = SimpleNamespace(storage_state=state)
    auth = DraftKingsAuth("a@b.c", "")
    auth.renewed(_storage([{"name": "session", "value": "old", "expires": time.time() + 9e5}]))
    await _sync(monkeypatch, page, auth)
    assert auth.to_state()["storage_state"] == fresh


@pytest.mark.asyncio
async def test_a_finished_login_keeps_no_password(monkeypatch):

    async def state():
        return _storage([{"name": "session", "value": "x"}])
    auth = DraftKingsAuth("a@b.c", "pw")
    await auth._capture(SimpleNamespace(context=SimpleNamespace(storage_state=state)))
    auth.signed_out()
    assert not auth.can_relogin
    assert await auth.ensure_token() == auth.token      # tries the cookies, sends no code


def test_a_new_login_starts_from_the_last_ones_browser():
    """Otherwise DraftKings sees a new device every time and asks who it is."""
    prior = DraftKingsAuth("a@b.c", "")
    prior.renewed(_storage([{"name": "device", "value": "x"}]))
    prior.signed_out()
    auth = BOOKS["draftkings"].auth_factory("a@b.c", "pw", prior)
    assert auth.device == prior.storage_state
    # An attempt abandoned half way doesn't forget it.
    assert BOOKS["draftkings"].auth_factory("a@b.c", "pw", auth).device == auth.device
    assert auth.token is None           # known device, not signed in


@pytest.mark.asyncio
async def test_cookies_from_the_last_login_are_not_a_new_one():
    old = {"name": "session_id", "value": "old", "domain": ".draftkings.com"}
    auth = DraftKingsAuth("a@b.c", "pw", device={"cookies": [old]})
    jar = [old]

    async def cookies():
        return jar

    page = SimpleNamespace(context=SimpleNamespace(cookies=cookies))
    assert not await auth._has_session_cookie(page)
    jar.append({**old, "value": "new"})
    assert await auth._has_session_cookie(page)


@pytest.mark.asyncio
async def test_draftkings_network_error_page_is_not_a_login():
    async def text(*_, **__):
        return "Sign Up Network Error Sorry, you're off our grid. Try Again"

    async def shape(*_):
        return {"text": "Network Error"}

    async def wait(_):
        pass

    page = SimpleNamespace(
        url="https://myaccount.draftkings.com/auth/login",
        inner_text=text, evaluate=shape, wait_for_timeout=wait,
    )
    auth = DraftKingsAuth("a@b.c", "pw")
    with pytest.raises(DraftKingsBotBlocked, match="not signed in"):
        await auth._settle(page)
    assert not auth.token


@pytest.mark.asyncio
async def test_the_first_sync_uses_the_login_browser_then_closes_it(monkeypatch):
    from sharp_edge.draftkings import browser
    closed = []

    async def noop(*_, **__):
        pass

    async def state():
        return _storage([{"name": "session", "value": "x"}])

    async def close():
        closed.append(1)
    context = SimpleNamespace(storage_state=state, close=close)
    page = SimpleNamespace(
        url="https://sportsbook.draftkings.com/", context=context, wait_for_timeout=noop,
        wait_for_load_state=noop, add_init_script=noop, on=lambda *_: None,
    )
    auth = DraftKingsAuth("a@b.c", "pw", session_key="dk:live-test")
    live = browser.LiveSession(context=context, page=page)
    monkeypatch.setitem(browser._sessions, "dk:live-test", live)
    await auth._capture(page)
    assert not closed

    client = dk_client.DraftKingsClient(auth=auth, session_key="dk:live-test:sync")
    assert await client._open() is live
    await client.close()
    assert not closed and auth.live_session() is live      # failed: kept for a retry
    client._finished = True
    await client.close()
    assert closed and auth.live_session() is None

    # A later login's browser under the same key is not this one's to use.
    auth._live = live
    monkeypatch.setitem(browser._sessions, "dk:live-test",
                        browser.LiveSession(context=context, page=page))
    assert auth.live_session() is None


def test_a_failed_login_request_is_noted_without_its_query():
    seen = {}
    auth = DraftKingsAuth("a@b.c", "pw")
    auth._watch(SimpleNamespace(on=lambda name, fn: seen.update({name: fn})))
    request = SimpleNamespace(
        method="POST", failure="net::ERR_FAILED",
        url="https://api.draftkings.com/auth/12345678/login?t=SECRET")
    seen["response"](SimpleNamespace(status=403, headers={"server": "AkamaiGHost"}, request=request))
    seen["response"](SimpleNamespace(status=200, headers={}, request=request))
    seen["requestfailed"](request)
    assert auth._failed == ["403 (AkamaiGHost) POST api.draftkings.com/auth/#/login",
                            "net::ERR_FAILED POST api.draftkings.com/auth/#/login"]
