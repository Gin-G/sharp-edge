"""The NBA board: parsing, projections, the pick rule, and the record."""

from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest
import pytest_asyncio

from sharp_edge.db.sqlite import SQLiteDatabase
from sharp_edge.nba import data, model, odds, screen, tracking
from sharp_edge.nfl.odds import Line


# ---------------------------------------------------------------- data

def _summary(completed=True):
    def side(home, abbr, pts):
        return {"homeAway": home, "score": pts, "team": {"abbreviation": abbr}}
    def athlete(pid, name, mins, pts):
        return {"athlete": {"id": pid, "displayName": name}, "starter": True,
                "stats": [mins, pts, "4-9", "2-5", "3", "5"]}
    names = ["MIN", "PTS", "FG", "3PT", "REB", "AST"]
    return {
        "header": {"competitions": [{
            "date": "2026-12-14T00:30Z", "status": {"type": {"completed": completed}},
            "competitors": [side("home", "IND", "122"), side("away", "DET", "108")]}]},
        "boxscore": {"players": [
            {"team": {"abbreviation": "IND"}, "statistics": [{"names": names, "athletes": [
                athlete("1", "Jaren Jackson Jr.", "32", "18"), athlete("2", "Bench Guy", "0", "0")]}]}]},
        "pickcenter": [{"provider": {"name": "DraftKings"},
                        "pointSpread": {"home": {"close": {"line": "+1.5", "odds": "EVEN"}}},
                        "total": {"over": {"close": {"line": "o215.5", "odds": "-115"}}}}],
    }


def test_box_score_rows():
    rows = data.parse_summary("9", _summary())
    assert len(rows) == 1                       # the DNP is not a zero-point game
    r = rows[0]
    assert r["date"] == "2026-12-13"            # a 7:30pm Eastern tip is not tomorrow
    assert (r["team"], r["opp"], r["home"]) == ("IND", "DET", True)
    assert (r["pts"], r["reb"], r["ast"], r["fg3m"]) == (18, 3, 5, 2)
    assert r["key"] == "jaren jackson"
    assert (r["spread_close"], r["spread_home_odds_close"], r["total_close"]) == (1.5, 100, 215.5)


def test_unfinished_game_has_no_rows():
    assert data.parse_summary("9", _summary(completed=False)) == []


# ---------------------------------------------------------------- model

def _history(days=20, star=30.0):
    """Two teams that only play each other: a star and a role player each."""
    rows = []
    start = date(2026, 11, 1)
    for i in range(days):
        for team, opp in (("AAA", "BBB"), ("BBB", "AAA")):
            for n, (mins, pts) in enumerate(((36, star), (24, 10.0))):
                rows.append({"game_id": str(i), "date": (start + timedelta(days=i)).isoformat(),
                             "player_id": f"{team}{n}", "player": f"{team} {n}",
                             "key": f"{team}{n}".lower(), "team": team, "opp": opp,
                             "home": team == "AAA", "starter": True, "min": float(mins),
                             "pts": pts, "reb": 5.0, "ast": 4.0, "fg3m": 1.0,
                             "spread_close": -2.5, "total_close": 220.0})
    return pd.DataFrame(rows)


GAME = [{"game_id": "x", "home": "AAA", "away": "BBB"}]


def test_projection_ignores_the_day_itself_and_after():
    hist = _history()
    cut = "2026-11-15"
    future = hist.copy()
    future.loc[future["date"] >= cut, ["pts", "min"]] = 99.0
    a = model.project(hist, cut, GAME)
    b = model.project(future, cut, GAME)
    pd.testing.assert_frame_equal(a, b)


def test_star_out_lifts_his_teammate_only():
    hist = _history()
    full = model.project(hist, "2026-11-21", GAME)
    short = model.project(hist, "2026-11-21", GAME, out={"AAA0"})
    assert "AAA0" not in short.index
    assert short.loc["AAA1", "proj_pts"] > full.loc["AAA1", "proj_pts"]
    assert short.loc["BBB1", "proj_pts"] == pytest.approx(full.loc["BBB1", "proj_pts"])


def test_no_projection_before_anyone_has_played():
    assert model.project(_history(2), "2026-11-03", GAME).empty


def test_probability():
    assert model.p_over("pts", 20, 19.5) > model.p_over("pts", 20, 24.5)
    # A whole-number line can push; what's left still sums to one.
    over = model.p_over("reb", 6.0, 6.0)
    assert 0.3 < over < 0.6
    for stat, mu in (("pts", 38.0), ("pts", 0.05), ("fg3m", 0.3), ("pra", 55.0)):
        assert 0 <= model.p_over(stat, mu, 2.5) <= 1
    mu = model.market_mean("pts", 0.55, 22.5)
    assert model.p_over("pts", mu, 22.5) == pytest.approx(0.55, abs=0.01)


# ---------------------------------------------------------------- odds

def test_simulated_games_are_not_nba_games():
    assert odds.teams_of("BOS Celtics (CURSE) @ LA Lakers (TAAPZ)") is None
    assert odds.teams_of("Denver Nuggets @ Los Angeles Lakers") == ("DEN", "LAL")


def _market(mt, name="Nikola Jokic", line=10.5):
    def runner(side, price):
        return {"runnerName": f"{name} {side.title()}", "handicap": line,
                "result": {"type": side}, "selectionId": 1 if side == "OVER" else 2,
                "winRunnerOdds": {"americanDisplayOdds": {"americanOddsInt": price}}}
    return {"marketType": mt, "marketId": mt, "marketStatus": "OPEN", "sgmMarket": True,
            "runners": [runner("OVER", -104), runner("UNDER", -128)]}


def test_only_full_game_main_lines_are_read():
    ev = {"event_id": "1", "name": "Denver Nuggets @ Los Angeles Lakers",
          "kickoff": "2026-12-24T03:10:00.000Z", "away": "DEN", "home": "LAL"}
    board = odds.Board()
    for mt in ("PLAYER_H_TOTAL_REBOUNDS", "PLAYER_J_1ST_QUARTER_POINTS",
               "PLAYER_K_ALT_TOTAL_POINTS", "PLAYER_B_TOTAL_POINTS_+_REB_+_AST",
               "PLAYER_B_TOTAL_POINTS_+_ASSISTS"):
        odds.absorb(board, ev, _market(mt))
    assert [ln.market for ln in board.lines] == ["reb", "pra"]
    ln = board.lines[0]
    assert (ln.key, ln.line, ln.over, ln.under) == ("nikola jokic", 10.5, -104, -128)


# ---------------------------------------------------------------- screen

def _proj(**over):
    row = {"player_id": "7", "key": "a b", "team": "DEN", "opp": "LAL", "home": False,
           "min": 34.0, "vacated_min": 0.0, "proj_pts": 25.0, "proj_reb": 8.0,
           "proj_ast": 6.0, "proj_fg3m": 2.0, "proj_pra": 39.0, **over}
    return pd.DataFrame([row])


def _line(market, line, over=-110, under=-110, key="a b"):
    return Line(market=market, player="A B", key=key, line=line, over=over, under=under,
                market_id=f"m{market}", over_selection=1, under_selection=2, event_id="1",
                event="Denver Nuggets @ Los Angeles Lakers",
                kickoff="2099-12-24T03:10:00.000Z")


def test_a_bigger_role_is_the_markets_call_not_an_edge():
    """Every line a third above our number: he's playing more tonight. Raw gaps
    are large; nothing is out of step with anything else, so there's no pick."""
    lines = [_line("pts", 32.5), _line("reb", 10.5), _line("ast", 7.5)]
    rows, _ = screen.price(lines, _proj(), {})
    assert all(r["p_market"] - r["p_model"] > 0.1 for r in rows)
    assert rows[0]["role"] > 1.2
    assert not any(r["pick"] for r in rows)


def test_one_stat_out_of_step_is_a_pick():
    # Assists: 6 projected, priced at 4.5.
    lines = [_line("pts", 24.5), _line("reb", 7.5), _line("ast", 4.5, over=-105, under=-115)]
    rows, _ = screen.price(lines, _proj(), {})
    picks = [r for r in rows if r["pick"]]
    assert [(r["market"], r["side"], r["odds"], r["fd_selection_id"]) for r in picks] == [
        ("ast", "OVER", -105, 1)]
    # The same board with him on the injury report.
    rows, _ = screen.price(lines, _proj(), {"a b": {"status": "Day-To-Day"}})
    assert not any(r["pick"] for r in rows)


def test_traded_player_is_not_priced_on_his_old_team():
    rows, unmatched = screen.price([_line("pts", 24.5)], _proj(team="BOS"), {})
    assert rows == [] and unmatched == ["A B"]


def test_too_few_lines_means_no_role_and_no_pick():
    rows, _ = screen.price([_line("ast", 4.5)], _proj(), {})
    assert rows[0]["role"] is None and not rows[0]["pick"]


# ---------------------------------------------------------------- record

@pytest_asyncio.fixture
async def db(tmp_path):
    d = SQLiteDatabase(f"sqlite:///{tmp_path}/t.db")
    await d.connect()
    yield d
    await d.close()


def _board(day, tipoff, line=4.5, over=-105, under=-115, pick=True, event="1", key="a b"):
    r = {"key": key, "market": "ast", "player": "A B", "player_id": "7", "team": "DEN",
         "event": "Denver Nuggets @ Los Angeles Lakers", "tipoff": tipoff, "line": line,
         "over": over, "under": under, "projection": 6.0, "p_model": 0.66, "p_adj": 0.62,
         "p_market": 0.49, "side": "OVER", "odds": over, "p_side": 0.62, "edge_pts": 13.0,
         "pick": pick, "fd_event_id": event}
    return screen.Board(day=day, rows=[r])


FUTURE = "2099-01-02T00:10:00.000Z"


@pytest.mark.asyncio
async def test_pick_is_fixed_while_the_line_keeps_moving(db):
    await tracking.record(db, _board("2099-01-01", FUTURE))
    # Later: priced shorter, and no longer a pick.
    await tracking.record(db, _board("2099-01-01", FUTURE, over=-140, under=110, pick=False))
    [r] = await db.list_nba_lines()
    assert (r["pick_side"], r["pick_odds"]) == ("OVER", -105)
    assert (r["open_over"], r["over_odds"]) == (-105, -140)
    assert tracking._clv(r) > 5                 # the market came to us


@pytest.mark.asyncio
async def test_nothing_is_written_after_tipoff(db):
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    await tracking.record(db, _board("2026-12-23", past))
    assert await db.list_nba_lines() == []
    # And a row whose game has since started isn't revised by a late board.
    await db.upsert_nba_lines(
        [{**tracking.to_rows(_board("2099-01-01", FUTURE), "2099-01-01T00:00:00+00:00")[0]}],
        "2099-01-01T00:00:00+00:00")
    late = tracking.to_rows(_board("2099-01-01", FUTURE, line=9.5), "x")
    await db.upsert_nba_lines(late, "2099-01-03T00:00:00+00:00")
    [r] = await db.list_nba_lines()
    assert r["line"] == 4.5


@pytest.mark.asyncio
async def test_card_is_set_once(db):
    two = _board("2099-01-01", FUTURE)
    two.rows += _board("2099-01-01", FUTURE, event="2", key="c d").rows
    await tracking.record(db, two)
    assert sum(r["on_card"] for r in await db.list_nba_lines()) == 2
    assert not await db.set_nba_card("2099-01-01", [("zz", "pts")])


async def _seed(db, day, key, pid, team="DEN"):
    row = tracking.to_rows(_board(day, FUTURE, key=key), "2020-01-01T00:00:00+00:00")[0]
    await db.upsert_nba_lines([{**row, "player_id": pid, "team": team}],
                              "2020-01-01T00:00:00+00:00")


@pytest.mark.asyncio
async def test_settlement(db, monkeypatch):
    today = data.today()
    day, old = (today - timedelta(days=1)).isoformat(), (today - timedelta(days=9)).isoformat()
    await _seed(db, day, "won", "1")
    await _seed(db, day, "sat out", "2")
    await _seed(db, day, "not final", "3", team="BOS")
    await _seed(db, old, "postponed", "4", team="BOS")
    box = pd.DataFrame([{"date": day, "player_id": "1", "team": "DEN", "pts": 20.0,
                         "reb": 5.0, "ast": 7.0, "fg3m": 1.0}])

    async def history(through=None):
        return box
    monkeypatch.setattr(data, "update_history", history)
    out = await tracking.settle(db)
    assert (out["settled"], out["waiting"]) == (3, 1)
    got = {r["player_key"]: (r["result"], r["actual"]) for r in await db.list_nba_lines()}
    assert got == {"won": ("WIN", 7.0), "sat out": ("VOID", None),
                   "not final": (None, None), "postponed": ("VOID", None)}
    rec = await tracking.track_record(db, since="2020-01-01")
    o = rec["overall"]
    assert (o["wins"], o["losses"], o["voids"], o["pending"]) == (1, 0, 2, 1)
    assert o["units"] == pytest.approx(100 / 105, abs=0.01)
    assert rec["lines"]["lines"] == 1


def test_grading_and_cards():
    assert tracking.grade("OVER", 6.0, 6.0) == "PUSH"
    assert tracking.grade("UNDER", 6.5, 6.0) == "WIN"
    assert tracking.grade(None, None, 6.0) is None
    leg = dict.fromkeys(("player", "team", "market", "pick_side", "pick_line", "actual"))
    def card(*results):
        return tracking._card("d", [{**leg, "pick_odds": 100, "result": r} for r in results])
    assert card("WIN", "WIN")["result"] == "WIN" and card("WIN", "WIN")["decimal_odds"] == 4.0
    assert card("WIN", "VOID")["result"] == "WIN" and card("WIN", "VOID")["decimal_odds"] == 2.0
    assert card("LOSS", None)["result"] == "LOSS"
    assert card("WIN", None)["result"] is None
    assert card("VOID", "VOID")["result"] == "VOID"
