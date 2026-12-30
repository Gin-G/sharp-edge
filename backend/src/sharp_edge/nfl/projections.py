"""Projections and schedule, read from the NFL-API service.

The projection model already exists — ``nfl-data-py``'s ``nfl_projections``
package, precomputed weekly by NFL-API's ``compute_projections`` job and served
from ``/projections/``. Nothing is refit here; this is a client.

Two things it does on top of a plain HTTP call, and both matter.

**Undo the availability discount.** Every component projection has already been
multiplied by ``exp_games``, the expected fraction of the week the player is
available for. That is right for season-long fantasy and wrong for a prop: a
prop is void if the man does not play, so the number to compare against a line
is the on-field rate, ``component / exp_games``. Skipping this reads every
player about 20% low.

**Say when the projection is preseason.** Week 1 projections are computed in
August off prior seasons and rookie priors, and they sit on a visibly different
scale from the market — see ``screen.calibrate_to_market`` for the measurement
and the correction. ``preseason`` on the response is what lets the screen apply
that correction only where it is needed.

**Between Monday night and Tuesday night, read last week's forecast instead.**
The board rolls to week N the moment week N-1 ends, and NFL-API publishes
week N on Tuesday night; until then its live row is still August's. But every run
also archives a forecast for each later week, so week N was projected during
week N-1. Over 2026 weeks 3-16 that forecast missed by almost exactly as much as
the final one, and August's missed by far more (EXPERIMENTS_NFL.md).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

import httpx

from ..config import settings
from .names import norm_name

logger = logging.getLogger(__name__)

DEFAULT_BASE = "https://nfl-api.nickknows.net"

COMPONENTS = ("passing_yards", "rushing_yards", "receiving_yards", "receptions",
              "passing_tds", "rushing_tds", "receiving_tds")

# Below this, dividing by exp_games turns a rounding error into a projection.
# A player expected to play a fifth of the week is not someone we have a read
# on either way.
_MIN_EXP_GAMES = 0.2

#: nflverse numbers the playoffs on from the regular season's 18 weeks.
LAST_REGULAR_WEEK = 18
SUPER_BOWL_WEEK = 22

def base_url() -> str:
    return (getattr(settings, "nfl_api_base", None) or DEFAULT_BASE).rstrip("/")


@dataclass
class WeekProjections:
    season: int
    week: int
    rows: list[dict]
    preseason: bool
    computed_at: Optional[str] = None
    # Weeks of football behind an archived forecast standing in for a live one
    # that has not been published yet. None when these are the live projections.
    as_of_week: Optional[int] = None

    def by_key(self) -> dict[str, dict]:
        """``{normalised name: row}``. Later rows lose — the API returns
        best-projected first, so the first row for a name is the one to keep."""
        out: dict[str, dict] = {}
        for r in self.rows:
            out.setdefault(r["key"], r)
        return out


async def fetch_projections(
    season: int, week: int, client: Optional[httpx.AsyncClient] = None,
    timeout: float = 30.0,
) -> WeekProjections:
    """The week's live projections, or last week's forecast of it while the live
    ones are still August's."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=timeout)

    async def get(as_of: Optional[int] = None) -> dict:
        params = {"season": season, "week": week, "limit": 2000}
        if as_of is not None:
            params["as_of"] = as_of
        r = await client.get(f"{base_url()}/projections/", params=params)
        r.raise_for_status()
        return r.json()

    try:
        data = await get()
        if data.get("status") == "no_data" and week > LAST_REGULAR_WEEK:
            # A playoff week has no August row to stand in: until Tuesday night's
            # run there is nothing. The games are still worth showing.
            return WeekProjections(season, week, rows=[], preseason=False)
        if data.get("status") != "success":
            raise RuntimeError(
                data.get("message") or f"projections unavailable: {data.get('status')}")
        live = _parse(data["data"], season, week)
        # The run during week N-1 had N-2 weeks behind it. Only that one: weeks 1
        # and 2 have nothing newer than August, and an older forecast was not
        # what got measured.
        if not live.preseason or week < 3:
            return live
        try:
            data = await get(week - 2)
            if data.get("status") == "success" and data.get("data"):
                earlier = _parse(data["data"], season, week)
                if not earlier.preseason:
                    earlier.as_of_week = week - 2
                    return earlier
        except Exception as exc:        # August is worse, but it is a board
            logger.warning("[nfl] last week's forecast of week %s unavailable: %s",
                           week, exc)
        return live
    finally:
        if own:
            await client.aclose()


def _parse(raw: list[dict], season: int, week: int) -> WeekProjections:
    rows = []
    computed = None
    for row in raw:
        eg = row.get("exp_games")
        eg = max(float(eg), _MIN_EXP_GAMES) if eg is not None else 1.0
        out = {
            "player": row.get("player_name"),
            "key": norm_name(row.get("player_name")),
            "player_id": row.get("player_id"),
            "position": row.get("position"),
            "team": row.get("team"),
            "exp_games": row.get("exp_games"),
            "prediction_type": row.get("prediction_type"),
            "projected_points": row.get("projected_points"),
        }
        for c in COMPONENTS:
            v = row.get(c)
            # Per game *played*: undo the availability discount baked into the
            # stored component. See the module docstring.
            out[c] = (float(v) / eg) if v is not None else None
        rows.append(out)
        computed = computed or row.get("computed_at")

    return WeekProjections(
        season=season, week=week, rows=rows,
        preseason=_is_preseason(computed, season) or _season_discounted(raw),
        computed_at=computed,
    )


def _is_preseason(computed_at: Optional[str], season: int) -> bool:
    """Was this projection computed before the season kicked off?

    A preseason projection has no in-season usage behind it — it is a prior,
    and it is on a different scale from the market. Before September 1st settles
    it; after that the date says nothing, because week 1 gets recomputed in
    September off the same prior seasons. See ``_season_discounted``.
    """
    if not computed_at:
        return True
    try:
        dt = datetime.fromisoformat(computed_at.replace("Z", "+00:00"))
    except ValueError:
        return True
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.date() < date(season, 9, 1)


def _season_discounted(raw: list[dict]) -> bool:
    """Did this board come off NFL-API's preseason path, whatever its date?

    Only that path scales a week by expected games over a season; the in-season
    one writes 1.0. Week 1 of 2026 was recomputed on September 12th from 2025's
    football, and the date alone called it in-season. A majority rather than any
    row: week 13 of 2026 carries 54 stray discounted rows out of 540.
    """
    eg = [float(r["exp_games"]) for r in raw if r.get("exp_games") is not None]
    return bool(eg) and sum(e < 1.0 for e in eg) > len(eg) / 2


async def fetch_schedule(
    season: int, week: Optional[int] = None,
    client: Optional[httpx.AsyncClient] = None, timeout: float = 30.0,
) -> list[dict]:
    """The season's games, with the closing lines nflverse carries."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=timeout)
    params = {"season": season}
    if week is not None:
        params["week"] = week
    try:
        r = await client.get(f"{base_url()}/schedules/", params=params)
        r.raise_for_status()
        data = r.json()
    finally:
        if own:
            await client.aclose()
    return data.get("data") or []


@dataclass
class Week:
    """The slate being bet, and the games in it."""
    season: int
    week: int
    games: list[dict]
    #: The Super Bowl has been played and next season's schedule is not out.
    over: bool = False

    @property
    def gamedays(self) -> list[str]:
        return sorted({g["gameday"] for g in self.games if g.get("gameday")})

    def window(self) -> tuple[datetime, datetime]:
        """UTC bracket wide enough to catch every kickoff in the week.

        Derived from the schedule rather than from a rule about today's date,
        which matters more than it sounds: a rule anchored on "the current
        Tuesday" finds nothing at all during the gap between the preseason and
        week 1, which is exactly when the first board goes up. Kickoff times
        are local and the API's gameday is a bare date, so the bracket opens
        the day before the first game and closes two days after the last —
        enough for a Monday night game to land in UTC Tuesday.
        """
        days = self.gamedays
        if not days:
            raise RuntimeError(f"week {self.season}-{self.week} has no gamedays")
        lo = date.fromisoformat(days[0]) - timedelta(days=1)
        hi = date.fromisoformat(days[-1]) + timedelta(days=2)
        return (datetime.combine(lo, time(0, 0), timezone.utc),
                datetime.combine(hi, time(0, 0), timezone.utc))


async def current_week(
    today: Optional[date] = None, client: Optional[httpx.AsyncClient] = None
) -> Week:
    """The week to build a board for.

    Resolved from the schedule rather than from a date rule, because the NFL
    calendar shifts year to year and bye weeks make arithmetic on week numbers
    wrong. The week we want is the earliest one that still has an unplayed
    game; once the last game of a week has been played, the next week is the
    board. In the gap before week 1 that resolves to week 1, which is the
    answer we want and the one a Tuesday-anchored rule gets wrong.
    """
    today = today or date.today()
    # The NFL season is labelled by the year it starts, and it runs into
    # January, so anything before March belongs to the previous season.
    season = today.year if today.month >= 3 else today.year - 1
    games = [g for g in await fetch_schedule(season, client=client)
             if g.get("week") is not None]
    if not games and today.month < 9:
        # March to May: the new schedule is not out, so last season is the latest.
        season -= 1
        games = [g for g in await fetch_schedule(season, client=client)
                 if g.get("week") is not None]
    if not games:
        raise RuntimeError(f"no schedule for season {season}")

    upcoming = [g for g in games if g.get("gameday") and g["gameday"] >= today.isoformat()]
    # Nothing left to play: sit on the last week. After the Super Bowl that is the
    # end; after any other week it is the day or so before the next round posts.
    week = min(g["week"] for g in upcoming) if upcoming else max(g["week"] for g in games)
    return Week(season=season, week=week,
                games=[g for g in games if g["week"] == week],
                over=not upcoming and week >= SUPER_BOWL_WEEK)
