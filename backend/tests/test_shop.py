"""Cross-book comparison, market categories, and keeping one bet one row."""

import csv
import json
from datetime import datetime, timedelta, timezone

import pytest

from sharp_edge import analysis, shop
from sharp_edge.db.sqlite import SQLiteDatabase
from sharp_edge.draftkings.client import DraftKingsClient


def q(book, line, a, b):
    return {"book": book, "line": line, "a": a, "b": b}


def test_better_price_and_no_false_arbitrage():
    r = shop.compare([q("fd", 220.5, -110, -110), q("dk", 220.5, -105, -115)], True)
    assert r["best_a"]["book"] == "dk" and r["best_b"]["book"] == "fd"
    assert r["arb"] is None and r["middle"] is None


def test_a_better_number_beats_a_better_price():
    total = shop.compare([q("fd", 220.5, -120, 100), q("dk", 222.5, 100, -120)], True)
    assert total["best_a"]["book"] == "fd"      # an over wants the low total
    assert total["best_b"]["book"] == "dk"
    spread = shop.compare([q("fd", 3.5, -120, 100), q("dk", 2.5, 100, -120)], False)
    assert spread["best_a"]["book"] == "fd"     # the away team wants the points
    assert spread["best_b"]["book"] == "dk"


def test_arbitrage():
    r = shop.compare([q("fd", None, 120, -140), q("dk", None, 105, -110)], False)
    arb = r["arb"]
    assert (arb["a"], arb["b"]) == ("fd", "dk")
    # Staked as told, either result returns the same.
    a, b = arb["stake_a_pct"], 100 - arb["stake_a_pct"]
    assert a * 2.2 == pytest.approx(b * (1 + 100 / 110), rel=0.01)
    assert a * 2.2 > 100


def test_middle_points_the_right_way():
    r = shop.compare([q("fd", 220.5, -110, -110), q("dk", 223.5, -110, -110)], True)
    m = r["middle"]
    assert (m["a"], m["a_line"], m["b"], m["b_line"], m["width"]) == (
        "fd", 220.5, "dk", 223.5, 3.0)
    assert 4 < m["miss_cost_pct"] < 5


def test_cheap_prices_across_a_hole_are_not_arbitrage():
    # Over 225.5 and under 220.5: both lose on everything between.
    r = shop.compare([q("fd", 225.5, 130, -160), q("dk", 220.5, -170, 130)], True)
    assert r["arb"] is None


def test_fanduel_and_espn_agree_on_which_side_is_which():
    fd = shop.fanduel_game_quotes([
        {"market": "spread", "event": "Denver Nuggets @ Los Angeles Lakers", "runners": [
            {"name": "Los Angeles Lakers", "odds": -114, "handicap": -3.5},
            {"name": "Denver Nuggets", "odds": -106, "handicap": 3.5}]}],
        lambda e: ("DEN", "LAL"))
    espn = shop.espn_game_quotes([{
        "status": {"type": {"state": "pre"}}, "competitions": [{
            "competitors": [{"homeAway": "home", "team": {"abbreviation": "LAL"}},
                            {"homeAway": "away", "team": {"abbreviation": "DEN"}}],
            "odds": [{"provider": {"name": "DraftKings"}, "pointSpread": {
                "home": {"close": {"line": "-3.5", "odds": "-111"}},
                "away": {"close": {"line": "+3.5", "odds": "-109"}}}}]}]}])
    key = ("DEN", "LAL", "spread")
    assert fd[key] == q("fanduel", 3.5, -106, -114)
    assert espn[key] == q("draftkings", 3.5, -109, -111)


# ---------------------------------------------------------------- categories

@pytest.mark.parametrize("code, want", [
    ("ANY_TIME_TOUCHDOWN_SCORER", "anytime_td"), ("TO_SCORE_2+_TOUCHDOWNS", "anytime_td"),
    ("PLAYER_X_ALT_RECEIVING_YARDS_MEDIUM", "yardage_props"),
    ("PLAYER_X_ALT_PASSING_TOUCHDOWNS_HIGH", "passing_tds"),
    ("TO_HIT_A_HOME_RUN", "home_run"), ("MATCH_HANDICAP_(2-WAY)", "spread"),
    ("TOTAL_POINTS_(OVER/UNDER)", "totals"), ("TO_RECORD_2+_TOTAL_BASES", "total_bases"),
    ("PLAYER_TO_RECORD_1+_HITS+RUNS+RBIS", "hits_runs_rbis"),
    ("PLAYER_TO_RECORD_A_HIT", "hits"), ("PLAYER_TO_RECORD_2+_HITS", "hits"),
    ("X+_REGULAR_SEASON_RECEIVING_YARDS", "futures"), ("MONEY_LINE", "moneyline"),
    ("TO_RECORD_35+_PTS_+_REB_+_AST", "pra_combo"),
    ("PLAYER_B_TOTAL_POINTS_+_ASSISTS", "pra_combo"), ("PLAYER_D_TOTAL_POINTS", "points"),
    ("PLAYER_I_TOTAL_MADE_3_POINT_FIELD_GOALS", "three_pointers"),
    ("PLAYER_H_TOTAL_REBOUNDS", "rebounds"), ("CUSTOMER_SPECIAL", "other"), (None, "other"),
])
def test_fanduel_codes(code, want):
    assert analysis.categorize_market_type(code) == want


def test_legs_without_a_code_use_the_market_name():
    dk = {"legs": json.dumps([{"market": "Anytime TD Scorer"}, {"market": "Moneyline"}])}
    assert analysis.get_leg_markets(dk) == {"anytime_td", "moneyline"}
    assert analysis.get_leg_markets({"legs": json.dumps(["Nuggets Moneyline"])}) == set()
    assert analysis.categorize_market("Jokic Over 10.5 Rebounds") == "rebounds"
    assert analysis.categorize_market("Over 220.5") == "totals"


@pytest.mark.parametrize("given, want", [
    ("+150", 2.5), ("-200", 1.5), ("\u2212110", 1.9091), (100, 2.0), (2.75, 2.75), (None, None)])
def test_draftkings_odds_are_stored_decimal(given, want):
    bet = DraftKingsClient.normalize_bet(
        DraftKingsClient.__new__(DraftKingsClient),
        {"betId": "1", "stake": 5, "status": "won", "displayOdds": given})
    assert bet["odds"] == want


# ---------------------------------------------------------------- duplicates

def _bet(bet_id, placed, **over):
    return {"bet_id": bet_id, "sportsbook": "Fanduel Sportsbook", "bet_type": "straight",
            "status": "SETTLED_WIN", "odds": 1.91, "closing_line": None, "ev": None,
            "stake": 5.0, "profit": 4.55, "time_placed": placed, "time_settled": placed,
            "sport": "", "league": "NFL", "bet_info": "", "legs": "[]", "leg_count": 1,
            "tags": "", "source": "fanduel", "raw_json": None, **over}


@pytest.mark.asyncio
async def test_imported_copy_of_a_synced_bet_counts_once(tmp_path):
    db = SQLiteDatabase(f"sqlite:///{tmp_path}/t.db")
    await db.connect()
    t = "2026-12-20T18:00:00Z"
    await db.upsert_bet("u", _bet("O/1", t))
    # The same bet from the CSV; one an hour later; the same bet at DraftKings.
    rows = [("p1", "FanDuel", "2026-12-20T18:00:40Z"), ("p2", "FanDuel", "2026-12-20T19:00:00Z"),
            ("p3", "Draftkings Sportsbook", t)]
    path = tmp_path / "bets.csv"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["bet_id", "sportsbook", "type", "status", "odds", "amount", "profit",
                    "time_placed_iso", "time_settled_iso", "sports", "leagues", "bet_info", "tags"])
        for bid, book, when in rows:
            w.writerow([bid, book, "straight", "SETTLED_WIN", 1.91, 5, 4.55, when, when,
                        "", "NFL", "x", ""])
    await db.import_pikkit_csv("u", str(path))
    await db.import_pikkit_csv("other", str(path))
    assert await db.drop_duplicate_imports("u") == 1
    assert {b["bet_id"] for b in await db.query_bets("u")} == {"O/1", "p2", "p3"}
    assert len(await db.query_bets("other")) == 3       # someone else's rows stay
    await db.close()


@pytest.mark.asyncio
async def test_nfl_line_archive_keeps_open_and_close(tmp_path):
    from sharp_edge.nfl import tracking
    db = SQLiteDatabase(f"sqlite:///{tmp_path}/t.db")
    await db.connect()
    tracking.configure(db)
    soon = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    gone = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()

    def board(line, over, kickoff=soon):
        return {"season": 2026, "week": 16, "props": [
            {"key": "a", "market": "receptions", "player": "A", "kickoff": kickoff,
             "line": line, "over_odds": over, "under_odds": -120}]}
    assert await tracking.archive_lines(board(4.5, -110)) == 1
    await tracking.archive_lines(board(5.5, 105))
    assert await tracking.archive_lines(board(9.5, 100, gone)) == 0
    [r] = await db.list_nfl_lines(2026)
    assert (r["open_line"], r["open_over"], r["line"], r["over_odds"]) == (4.5, -110, 5.5, 105)
    await db.close()
