"""The aggregator feed: pivoting, devigging, quota, and multi-book pricing."""

import httpx
import pytest

from sharp_edge import books
from sharp_edge.oddsapi import props
from sharp_edge.oddsapi.client import (
    QUOTA_FLOOR,
    OddsAPI,
    OddsAPIError,
    OddsAPIQuotaExhausted,
    _same_day,
)


def _norm(s):
    return s.lower().strip()


def _event(bookmakers):
    return {
        "id": "evt1",
        "commence_time": "2026-09-23T23:05:00Z",
        "home_team": "Boston Red Sox",
        "away_team": "Oakland Athletics",
        "bookmakers": bookmakers,
    }


def _hits_market(over=-180, under=140, player="Rafael Devers"):
    return {
        "key": "batter_hits",
        "outcomes": [
            {"name": "Over", "description": player, "price": over, "point": 0.5},
            {"name": "Under", "description": player, "price": under, "point": 0.5},
        ],
    }


# --------------------------------------------------------------------------
# Devig
# --------------------------------------------------------------------------

def test_devig_removes_the_margin_and_reports_it():
    # -180 / +140 implies .643 + .417 = 1.060 — a six-point hold.
    fair = props.two_way_devig(-180, 140)
    assert fair["overround"] == pytest.approx(1.060, abs=1e-3)
    assert fair["p_over"] + fair["p_under"] == pytest.approx(1.0, abs=1e-3)
    # The favourite stays the favourite, just without the vig on top.
    assert fair["p_over"] == pytest.approx(0.607, abs=1e-3)


def test_devig_needs_both_sides():
    """A one-sided quote is exactly what this cannot improve on, so it says so
    rather than inventing a margin."""
    assert props.two_way_devig(-180, None) is None
    assert props.two_way_devig(None, 140) is None


# --------------------------------------------------------------------------
# Pivot
# --------------------------------------------------------------------------

def test_parse_event_pivots_to_book_market_player():
    parsed = props.parse_event(
        _event([{"key": "draftkings", "markets": [_hits_market()]}]),
        {"batter_hits": "hits"},
        _norm,
    )
    entry = parsed["draftkings"]["hits"]["rafael devers"]
    assert entry["over"] == -180
    assert entry["under"] == 140
    assert entry["line"] == 0.5
    assert entry["event"] == "Oakland Athletics @ Boston Red Sox"
    assert entry["p_over"] == pytest.approx(0.607, abs=1e-3)


def test_parse_event_keeps_books_separate():
    """The whole point of the aggregator: the same leg at two prices."""
    parsed = props.parse_event(
        _event([
            {"key": "draftkings", "markets": [_hits_market(over=-180)]},
            {"key": "fanduel", "markets": [_hits_market(over=-155)]},
        ]),
        {"batter_hits": "hits"},
        _norm,
    )
    assert parsed["draftkings"]["hits"]["rafael devers"]["over"] == -180
    assert parsed["fanduel"]["hits"]["rafael devers"]["over"] == -155


def test_yes_no_folds_to_the_over_side():
    """Anytime-TD is quoted Yes/No and to-record-a-hit Over/Under, but both ask
    whether the thing happens — so both land on `over`."""
    parsed = props.parse_event(
        _event([{"key": "draftkings", "markets": [{
            "key": "player_anytime_td",
            "outcomes": [
                {"name": "Yes", "description": "Bijan Robinson", "price": -110},
                {"name": "No", "description": "Bijan Robinson", "price": -120},
            ],
        }]}]),
        {"player_anytime_td": "anytime_td"},
        _norm,
    )
    entry = parsed["draftkings"]["anytime_td"]["bijan robinson"]
    assert entry["over"] == -110
    assert entry["under"] == -120


def test_unrequested_markets_are_dropped():
    parsed = props.parse_event(
        _event([{"key": "draftkings", "markets": [
            _hits_market(),
            {"key": "batter_total_bases", "outcomes": [
                {"name": "Over", "description": "Rafael Devers", "price": 100},
            ]},
        ]}]),
        {"batter_hits": "hits"},
        _norm,
    )
    assert set(parsed["draftkings"]) == {"hits"}


def test_outcomes_without_a_player_are_skipped():
    """A market-level outcome carries no `description`; it is not a prop."""
    parsed = props.parse_event(
        _event([{"key": "draftkings", "markets": [{
            "key": "batter_hits",
            "outcomes": [{"name": "Over", "price": -180, "point": 0.5}],
        }]}]),
        {"batter_hits": "hits"},
        _norm,
    )
    assert parsed.get("draftkings", {}).get("hits", {}) == {}


# --------------------------------------------------------------------------
# Screen-facing projection
# --------------------------------------------------------------------------

def test_hit_odds_projects_one_book_onto_the_screens_shape():
    slate = props.parse_event(
        _event([{"key": "draftkings", "markets": [_hits_market()]}]),
        {"batter_hits": "hits"},
        _norm,
    )
    out = props.hit_odds(slate, "draftkings")
    assert out["rafael devers"]["odds"] == -180
    assert out["rafael devers"]["devig_p"] == pytest.approx(0.607, abs=1e-3)
    # No bet-slip handles exist in an aggregator quote, and the screens read
    # these keys — so they are present and explicitly None rather than absent.
    assert out["rafael devers"]["market_id"] is None
    assert out["rafael devers"]["selection_id"] is None


def test_hit_odds_for_a_book_that_did_not_quote_is_empty_not_an_error():
    slate = props.parse_event(
        _event([{"key": "draftkings", "markets": [_hits_market()]}]),
        {"batter_hits": "hits"},
        _norm,
    )
    assert props.hit_odds(slate, "betmgm") == {}


def test_books_in_ignores_the_meta_key():
    assert props.books_in({"draftkings": {}, "fanduel": {}, "_meta": {}}) == [
        "draftkings", "fanduel"
    ]


# --------------------------------------------------------------------------
# Quota
# --------------------------------------------------------------------------

def test_quota_is_read_off_the_response_headers():
    api = OddsAPI("k")
    api._read_quota(httpx.Response(200, headers={
        "x-requests-remaining": "431", "x-requests-used": "69",
    }))
    assert (api.remaining, api.used) == (431, 69)


def test_quota_floor_stops_the_fetcher_before_the_month_is_spent():
    api = OddsAPI("k")
    api.remaining = QUOTA_FLOOR
    with pytest.raises(OddsAPIQuotaExhausted):
        api._check_quota()


def test_quota_check_passes_before_any_call_has_landed():
    """`remaining` is None until the first response — which is not zero, and
    must not be treated as it."""
    OddsAPI("k")._check_quota()


def test_a_missing_key_fails_loudly_at_construction():
    with pytest.raises(OddsAPIError):
        OddsAPI("")


@pytest.mark.asyncio
async def test_401_is_reported_as_key_or_quota():
    api = OddsAPI("k", transport=httpx.MockTransport(
        lambda req: httpx.Response(401, text="unauthorized")
    ))
    async with httpx.AsyncClient(transport=api._transport) as client:
        with pytest.raises(OddsAPIError, match="quota"):
            await api._get(client, "/sports/x/events", {})


@pytest.mark.asyncio
async def test_one_events_failure_does_not_sink_the_slate():
    """A game whose props are not posted yet costs that game's prices only."""
    api = OddsAPI("k", transport=httpx.MockTransport(
        lambda req: httpx.Response(404, text="nope")
    ))
    async with httpx.AsyncClient(transport=api._transport) as client:
        assert await api.fetch_event_props(client, "s", "e", ["batter_hits"]) == {}


# --------------------------------------------------------------------------
# Date handling
# --------------------------------------------------------------------------

def test_same_day_accepts_a_late_start_that_stamps_as_tomorrow_utc():
    from datetime import date

    # 01:05 UTC on the 24th is a 7:05pm first pitch on the 23rd in Denver.
    assert _same_day("2026-09-24T01:05:00Z", date(2026, 9, 23))
    assert _same_day("2026-09-23T17:05:00Z", date(2026, 9, 23))
    assert not _same_day("2026-09-25T17:05:00Z", date(2026, 9, 23))
    assert not _same_day(None, date(2026, 9, 23))
    assert not _same_day("not-a-date", date(2026, 9, 23))


# ---------------------------------------------------------------------------
# Our picks at every book (oddsapi/picks.py)
# ---------------------------------------------------------------------------

from datetime import datetime, timedelta, timezone

from sharp_edge.oddsapi import picks as pick_prices

_SOON = (datetime.now(timezone.utc) + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
_REMATCH = (datetime.now(timezone.utc) + timedelta(hours=53)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pick(**kw):
    return {"player": "Keyonte George", "key": "keyonte george", "team": "UTAH",
            "market": "ast", "line": 8.5, "side": "UNDER", "odds": -110,
            "event": "New York Knicks @ Utah Jazz", "start": _SOON, **kw}


def _ast(book, line, over, under, player="Keyonte George"):
    return {"key": book, "markets": [{"key": "player_assists", "outcomes": [
        {"name": "Over", "description": player, "price": over, "point": line},
        {"name": "Under", "description": player, "price": under, "point": line}]}]}


@pytest.fixture
def picks_feed(monkeypatch):
    """The aggregator, with the paid requests it was sent."""
    monkeypatch.setattr(pick_prices, "_state", {})
    monkeypatch.setattr(pick_prices.settings, "odds_api_key", "k")
    paid = []

    def feed(bookmakers, remaining="400", status=200):
        def handler(request):
            headers = {"x-requests-remaining": remaining}
            if request.url.path.endswith("/events"):
                return httpx.Response(status, headers=headers, json=[
                    {"id": i, "home_team": "Utah Jazz", "away_team": "New York Knicks",
                     "commence_time": t} for i, t in (("tonight", _SOON), ("rematch", _REMATCH))]
                    + [{"id": "other", "home_team": "Chicago Bulls",
                        "away_team": "Boston Celtics", "commence_time": _SOON}])
            paid.append((request.url.path.split("/")[-2], request.url.params["markets"]))
            return httpx.Response(200, headers=headers, json={
                "id": "tonight", "home_team": "Utah Jazz", "away_team": "New York Knicks",
                "commence_time": _SOON, "bookmakers": bookmakers})
        return httpx.MockTransport(handler)
    return feed, paid


@pytest.mark.asyncio
async def test_only_the_games_and_markets_we_picked_are_paid_for(picks_feed):
    feed, paid = picks_feed
    mine = [_pick(), _pick(key="x", player="X"), _pick(market="reb", key="y", player="Y")]
    assert pick_prices.cost("nba", mine) == 2
    transport = feed([_ast("fanduel", 8.5, -120, -110)])
    await pick_prices.check("nba", mine, transport)
    assert paid == [("tonight", "player_assists,player_rebounds")]
    # Pressed again straight away: the first answer stands.
    await pick_prices.check("nba", mine, transport)
    assert len(paid) == 1


@pytest.mark.asyncio
async def test_the_reserve_and_a_dead_feed_spend_nothing(picks_feed):
    feed, paid = picks_feed
    await pick_prices.check("nba", [_pick()], feed([], remaining=str(QUOTA_FLOOR)))
    assert paid == [] and "used up" in pick_prices._state["nba"]["error"]
    await pick_prices.check("nba", [_pick()], feed([], status=500))
    assert paid == [] and "Try again" in pick_prices._state["nba"]["error"]


@pytest.mark.parametrize("quote, wins", [
    ((8.5, -105), True),        # same number, better price
    ((8.5, -110), False),       # no different
    ((9.5, -112), True),        # an under wants the higher number
    ((9.5, -150), False),       # ...but not at any price
    ((7.5, +120), False),       # better price, worse number: not comparable
])
def test_what_counts_as_beating_fanduel(quote, wins):
    line, under = quote
    slate = props.parse_event(
        {"commence_time": _SOON, "bookmakers": [
            _ast("fanduel", 8.5, -120, -110), _ast("draftkings", line, -110, under)]},
        {"player_assists": "ast"}, lambda s: s.lower())
    row = pick_prices.price_picks(slate, [_pick()])[0]
    assert row["quotes"]["draftkings"] == {"line": line, "odds": under}
    assert row["best"] == ("draftkings" if wins else None)


def test_another_nights_prices_are_not_shown_on_tonights_pick():
    slate = props.parse_event(
        {"commence_time": _REMATCH, "bookmakers": [_ast("draftkings", 8.5, -110, +200)]},
        {"player_assists": "ast"}, lambda s: s.lower())
    assert pick_prices.price_picks(slate, [_pick()])[0]["quotes"] == {}


def test_an_arbitrage_names_each_side_and_what_to_stake():
    def slate(start):
        return props.parse_event(
            {"commence_time": start, "bookmakers": [
                _ast("fanduel", 8.5, +110, -140), _ast("draftkings", 8.5, -130, +105)]},
            {"player_assists": "ast"}, lambda s: s.lower())
    found, compared = pick_prices.arbs(slate(_SOON))
    assert compared == 1 and len(found) == 1
    a = found[0]
    assert (a["over"]["book"], a["under"]["book"]) == ("fanduel", "draftkings")
    over, under = a["over_stake_pct"], 100 - a["over_stake_pct"]
    assert over * 2.10 == pytest.approx(100 + a["return_pct"], abs=0.2)
    assert under * 2.05 == pytest.approx(100 + a["return_pct"], abs=0.2)
    # A game under way is priced live at one book and stale at another.
    assert pick_prices.arbs(slate("2026-01-01T00:00:00Z")) == ([], 0)


def test_a_second_number_for_a_player_does_not_overwrite_the_first():
    ladder = {"key": "batter_hits", "outcomes": [
        {"name": "Over", "description": "Rafael Devers", "price": p, "point": n}
        for n, p in ((0.5, -180), (1.5, 260))]}
    slate = props.parse_event(_event([{"key": "draftkings", "markets": [ladder]}]),
                              {"batter_hits": "hits"}, _norm)
    e = slate["draftkings"]["hits"]["rafael devers"]
    assert (e["line"], e["over"]) == (0.5, -180)


@pytest.mark.asyncio
async def test_the_mlb_card_is_what_gets_priced(picks_feed, monkeypatch):
    """Only legs FanDuel still has up, in the right game of a doubleheader."""
    from sharp_edge import batters, tracking
    from sharp_edge.fanduel import odds as fd
    late = (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M:%SZ")

    async def posted(**kw):
        return {"odds": {"jose ramirez": {
            "odds": -210, "event_start": _SOON,
            "event_name": "Athletics (J Perkins) @ Cleveland Guardians (G Williams)"}}}
    monkeypatch.setattr(batters, "get_cached", lambda: object())
    monkeypatch.setattr(batters, "warm_status", lambda: {"cached_date": "2026-09-20"})
    monkeypatch.setattr(tracking, "get_parlay", lambda day: {"legs": [
        {"batter": "José Ramírez", "team": "Cleveland Guardians", "fd_odds": -205},
        {"batter": "Already Playing", "team": "New York Mets", "fd_odds": -190}]})
    monkeypatch.setattr(fd, "cached_hit_odds", posted)

    mine = await pick_prices.current_picks("mlb")
    assert [(p["player"], p["odds"], p["event"]) for p in mine] == [
        ("José Ramírez", -210, "Athletics @ Cleveland Guardians")]
    assert pick_prices.cost("mlb", mine) == 1

    paid = []

    def handler(request):
        head = {"x-requests-remaining": "400"}
        game = {"home_team": "Cleveland Guardians", "away_team": "Athletics"}
        if request.url.path.endswith("/events"):
            return httpx.Response(200, headers=head, json=[
                {"id": "game1", "commence_time": _SOON, **game},
                {"id": "game2", "commence_time": late, **game}])
        paid.append((request.url.path.split("/")[-2], request.url.params["markets"]))
        return httpx.Response(200, headers=head, json={
            "id": "game1", "commence_time": _SOON, **game, "bookmakers": [
                {"key": b, "markets": [_hits_market(over=o, player="Jose Ramirez")]}
                for b, o in (("fanduel", -210), ("betmgm", -180))]})
    await pick_prices.check("mlb", mine, httpx.MockTransport(handler))
    assert paid == [("game1", "batter_hits")]
    row = (await pick_prices.as_payload("mlb", can_check=True))["rows"][0]
    assert row["best"] == "betmgm" and row["quotes"]["betmgm"]["odds"] == -180


@pytest.mark.asyncio
async def test_no_mlb_board_is_not_an_empty_card(monkeypatch):
    from sharp_edge import batters
    monkeypatch.setattr(batters, "get_cached", lambda: None)
    assert await pick_prices.current_picks("mlb") is None


def test_two_hits_is_not_a_price_for_one():
    def hits(line, over):
        return {"key": "batter_hits", "outcomes": [
            {"name": "Over", "description": "Rafael Devers", "price": over, "point": line}]}
    slate = props.parse_event(
        {"commence_time": _SOON, "bookmakers": [
            {"key": "fanduel", "markets": [hits(1.5, 240)]},
            {"key": "draftkings", "markets": [hits(0.5, -170)]}]},
        {"batter_hits": "hits"}, _norm)
    row = pick_prices.price_picks(slate, [_pick(
        key="rafael devers", market="hits", line=0.5, side="OVER", odds=-200)])[0]
    assert list(row["quotes"]) == ["draftkings"] and row["best"] == "draftkings"
