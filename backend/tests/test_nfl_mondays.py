"""By Monday one game is left. It is still corrected with the whole week."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from sharp_edge.db.base import iso_utc
from sharp_edge.db.sqlite import SQLiteDatabase
from sharp_edge.nfl import availability, model, odds, projections, screen, tracking

NOW = datetime.now(timezone.utc)
SLOPE, INTERCEPT = 0.9, 3.0


def _archived(i, kickoff, line=None):
    line = line or 20.5 + 3 * i
    return {"season": 2026, "week": 12, "player_key": f"sunday {i}", "market": "receiving_yards",
            "player": f"Sunday {i}", "kickoff": iso_utc(kickoff), "line": line,
            "over_odds": -114, "under_odds": -114, "projection": SLOPE * line + INTERCEPT,
            "seen_at": iso_utc(kickoff - timedelta(hours=1))}


@pytest.fixture
def monday(monkeypatch):
    kick = (NOW + timedelta(hours=5)).isoformat()

    async def week(today=None, client=None):
        return projections.Week(2026, 12, [
            {"season": 2026, "week": 12, "game_type": "REG", "gameday": NOW.date().isoformat(),
             "home_team": "KC", "away_team": "BUF"}])

    async def proj(season, wk, client=None, timeout=30.0):
        return projections.WeekProjections(season, wk, preseason=False, rows=[
            {"player": "A Receiver", "key": "a receiver", "player_id": "1", "position": "WR",
             "team": "KC", "receptions": 4.5, "receiving_yards": 57.0}])
    board = odds.Board()
    board.lines.append(odds.Line(
        market="receiving_yards", player="A Receiver", key="a receiver", line=60.5,
        over=-114, under=-114, market_id="m", over_selection=1, under_selection=2,
        event_id="e", event="Buffalo Bills @ Kansas City Chiefs", kickoff=kick))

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


@pytest.mark.asyncio
async def test_monday_is_corrected_with_sundays_lines(monday, monkeypatch):
    async def played(season, week):
        return [_archived(i, NOW - timedelta(days=1)) for i in range(20)]
    monkeypatch.setattr(tracking, "played_lines", played)
    board = await screen.build_board()
    row, = board.props                       # Sunday's players are not back on the board
    assert row["residual"] == pytest.approx(57.0 - (SLOPE * 60.5 + INTERCEPT), abs=0.1)
    assert board.fits["receiving_yards"]["n"] == 21
    assert board.prob_fits["receiving_yards"]["offset"] is not None


@pytest.mark.asyncio
async def test_a_failed_archive_read_does_not_cost_the_board(monday, monkeypatch):
    async def broken(season, week):
        raise OSError("db away")
    monkeypatch.setattr(tracking, "played_lines", broken)
    row, = (await screen.build_board()).props
    assert row["residual"] == pytest.approx(57.0 - 60.5, abs=0.1)


@pytest.mark.asyncio
async def test_only_started_games_and_only_this_week(tmp_path, monkeypatch):
    """Read from another thread's loop, the way the board is really built."""
    db = SQLiteDatabase(f"sqlite:///{tmp_path}/t.db")
    await db.connect()
    try:
        await db.upsert_nfl_lines([
            _archived(1, NOW - timedelta(hours=1)), _archived(2, NOW + timedelta(hours=1)),
            {**_archived(3, NOW - timedelta(days=7)), "week": 11}])
        monkeypatch.setattr(tracking, "_db", None)
        monkeypatch.setattr(tracking, "_loop", None)
        tracking.configure(db)
        rows = await asyncio.to_thread(
            lambda: asyncio.run(tracking.played_lines(2026, 12)))
        assert [r["player_key"] for r in rows] == ["sunday 1"]
        assert rows == await tracking.played_lines(2026, 12)
    finally:
        await db.close()
