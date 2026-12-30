"""Weeks 19-22: nflverse's numbers for the playoffs, end to end."""

from datetime import date

import httpx
import pandas as pd
import pytest

from sharp_edge.nfl import availability, model, odds, projections, screen, tracking


def _game(week, kind, day, home="KC", away="BUF"):
    return {"season": 2026, "week": week, "game_type": kind, "gameday": day,
            "home_team": home, "away_team": away}


SEASON = [_game(18, "REG", "2027-01-10"), _game(19, "WC", "2027-01-16"),
          _game(19, "WC", "2027-01-18"), _game(22, "SB", "2027-02-14")]


async def _week(day, by_season):
    def handler(request):
        return httpx.Response(200, json={
            "data": by_season.get(int(request.url.params["season"]), [])})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await projections.current_week(day, client=client)


@pytest.mark.asyncio
@pytest.mark.parametrize("day,week,over", [
    (date(2027, 1, 10), 18, False), (date(2027, 1, 12), 19, False),
    (date(2027, 1, 30), 22, False), (date(2027, 2, 15), 22, True),
    (date(2027, 4, 1), 22, True)])
async def test_the_board_follows_the_playoffs_and_then_stops(day, week, over):
    wk = await _week(day, {2026: SEASON})
    assert (wk.season, wk.week, wk.over) == (2026, week, over)


@pytest.mark.asyncio
async def test_a_round_that_has_not_been_posted_is_not_the_end():
    wk = await _week(date(2027, 1, 11), {2026: SEASON[:1]})
    assert (wk.week, wk.over) == (18, False)


@pytest.mark.asyncio
async def test_the_new_schedule_takes_over_when_it_is_out():
    wk = await _week(date(2027, 5, 20), {
        2026: SEASON, 2027: [{**_game(1, "REG", "2027-09-09"), "season": 2027}]})
    assert (wk.season, wk.week, wk.over) == (2027, 1, False)


@pytest.mark.asyncio
async def test_a_playoff_week_waits_for_its_projections():
    """There is no August row for week 19, so before Tuesday there are none."""
    def handler(request):
        return httpx.Response(200, json={"status": "no_data", "data": [], "message": "none"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert (await projections.fetch_projections(2026, 19, client=client)).rows == []
        with pytest.raises(RuntimeError):
            await projections.fetch_projections(2026, 12, client=client)


@pytest.mark.asyncio
async def test_after_the_super_bowl_the_board_is_empty_and_says_so(monkeypatch):
    async def week(today=None, client=None):
        return projections.Week(2026, 22, [SEASON[-1]], over=True)
    monkeypatch.setattr(screen.nfl_proj, "current_week", week)
    out = screen.as_payload(await screen.build_board())
    assert out["season_over"] and out["props"] == [] and out["suggestions"] == []


@pytest.mark.asyncio
async def test_one_game_is_corrected_with_the_season_not_with_itself(monkeypatch):
    async def week(today=None, client=None):
        return projections.Week(2026, 22, [SEASON[-1]])

    async def proj(season, wk, client=None, timeout=30.0):
        return projections.WeekProjections(season, wk, preseason=False, rows=[
            {"player": "A Receiver", "key": "a receiver", "player_id": "1", "position": "WR",
             "team": "KC", "receptions": 4.5, "receiving_yards": 57.0}])
    board = odds.Board()
    board.lines.append(odds.Line(
        market="receiving_yards", player="A Receiver", key="a receiver", line=60.5,
        over=-114, under=-114, market_id="m", over_selection=1, under_selection=2,
        event_id="e", event="Buffalo Bills @ Kansas City Chiefs",
        kickoff="2027-02-14T23:30:00.000Z"))

    async def fd(window, state="CO", force=False):
        return {"board": board, "age_seconds": 1, "error": None}
    monkeypatch.setattr(screen.nfl_proj, "current_week", week)
    monkeypatch.setattr(screen.nfl_proj, "fetch_projections", proj)
    monkeypatch.setattr(screen.nfl_odds, "cached_board", fd)
    monkeypatch.setattr(screen.nfl_avail, "week_board",
                        lambda s, w, force=False: availability.Board(s, w))
    monkeypatch.setattr(screen.nfl_avail, "usage_baseline", lambda s, w, force=False: {})
    monkeypatch.setattr(screen.altparlay, "recent_values", lambda s, w, force=False: {})
    monkeypatch.setattr(screen.gamemodel, "_schedule", lambda force=False: [])
    row, = (await screen.build_board()).props
    slope, intercept = model.PLAYOFF_FITS["receiving_yards"]
    assert row["residual"] == pytest.approx(57.0 - (slope * 60.5 + intercept), abs=0.1)


def test_a_playoff_pick_settles_on_its_own_week(monkeypatch):
    stats = pd.DataFrame([
        {"week": 18, "season_type": "REG", "team": "KC", "player_display_name": "A Receiver",
         "receiving_yards": 10.0},
        {"week": 19, "season_type": "POST", "team": "KC", "player_display_name": "A Receiver",
         "receiving_yards": 88.0}])
    snaps = pd.DataFrame([{"week": 19, "game_type": "WC", "team": "KC", "player": "No Target",
                           "offense_snaps": 30.0, "st_snaps": 0.0}])
    monkeypatch.setattr(pd, "read_parquet",
                        lambda url, **kw: snaps if "snap" in url else stats)
    out, played = tracking._load_actuals(2026, 19)
    assert out["a receiver"]["receiving_yards"] == 88.0
    assert out["no target"] == {} and played == {"KC"}
