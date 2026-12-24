"""NBA box scores, schedule and injuries, from ESPN.

ESPN rather than nba_api because NBA.com refuses this network: stats.nba.com
never answers and cdn.nba.com returns 403 from Akamai (measured 2026-12-23).
ESPN's site API is open, and one request per game returns both teams' full box
score plus the book's opening and closing game lines.

History is kept in one parquet file on the same volume as the Statcast cache.
A finished game never changes, so each is fetched once; a cold start fetches
last season and this one (about 1,700 games, a couple of minutes).
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import httpx
import pandas as pd

from ..nfl.names import norm_name

logger = logging.getLogger(__name__)

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
EASTERN = ZoneInfo("America/New_York")
_MAX_CONCURRENCY = 8

#: Regular season, play-in and playoffs. Preseason (1) is excluded: rotations
#: there say nothing about minutes.
SEASON_TYPES = (2, 3, 5)

STATS = ("pts", "reb", "ast", "fg3m")

#: ESPN's abbreviations, by the club names FanDuel uses.
TEAM_ABBR = {
    "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN",
    "Charlotte Hornets": "CHA", "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE",
    "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN", "Detroit Pistons": "DET",
    "Golden State Warriors": "GS", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
    "Los Angeles Clippers": "LAC", "LA Clippers": "LAC", "Los Angeles Lakers": "LAL",
    "Memphis Grizzlies": "MEM", "Miami Heat": "MIA", "Milwaukee Bucks": "MIL",
    "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NO",
    "New York Knicks": "NY", "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL",
    "Philadelphia 76ers": "PHI", "Phoenix Suns": "PHX", "Portland Trail Blazers": "POR",
    "Sacramento Kings": "SAC", "San Antonio Spurs": "SA", "Toronto Raptors": "TOR",
    "Utah Jazz": "UTAH", "Washington Wizards": "WSH",
}


def cache_path() -> Path:
    base = os.environ.get("SHARP_EDGE_CACHE_DIR")
    root = Path(base) if base else Path.home() / ".pybaseball_cache"
    return root / "nba_player_games.parquet"


def slate_date(iso: str) -> str:
    """The Eastern calendar date a tip-off belongs to.

    ESPN stamps UTC, where a 7pm Eastern game is already tomorrow."""
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return dt.astimezone(EASTERN).date().isoformat()


def today() -> date:
    return datetime.now(EASTERN).date()


def season_start(d: date) -> date:
    """October 1 of the season ``d`` falls in."""
    return date(d.year if d.month >= 10 else d.year - 1, 10, 1)


def _num(v) -> Optional[float]:
    """A number out of ESPN's '-5.5', 'o215.5', 'EVEN' or None."""
    if v is None:
        return None
    s = str(v).strip().lstrip("ou+")
    if s.upper() == "EVEN":
        return 100.0
    if s.upper() == "PK":
        return 0.0
    try:
        return float(s)
    except ValueError:
        return None


def _made(v) -> float:
    return float(str(v).split("-")[0] or 0)


def game_lines(pickcenter: list) -> dict:
    """The first book's opening and closing game lines, home side for the
    spread. ESPN names the book; it has been DraftKings all of 2026-27."""
    pc = next((p for p in pickcenter or [] if p and p.get("pointSpread")), None)
    if not pc:
        return {}
    def pick(group, side, when, field):
        return _num((((pc.get(group) or {}).get(side) or {}).get(when) or {}).get(field))
    out = {"line_book": (pc.get("provider") or {}).get("name")}
    for when in ("open", "close"):
        out[f"spread_{when}"] = pick("pointSpread", "home", when, "line")
        out[f"total_{when}"] = pick("total", "over", when, "line")
        out[f"spread_home_odds_{when}"] = pick("pointSpread", "home", when, "odds")
        out[f"spread_away_odds_{when}"] = pick("pointSpread", "away", when, "odds")
        out[f"over_odds_{when}"] = pick("total", "over", when, "odds")
        out[f"under_odds_{when}"] = pick("total", "under", when, "odds")
        out[f"ml_home_{when}"] = pick("moneyline", "home", when, "odds")
        out[f"ml_away_{when}"] = pick("moneyline", "away", when, "odds")
    return out


def parse_summary(game_id: str, payload: dict) -> list[dict]:
    """One row per player who took the floor in a finished game."""
    comp = payload["header"]["competitions"][0]
    if not comp["status"]["type"].get("completed"):
        return []
    sides = {c["homeAway"]: c for c in comp["competitors"]}
    abbr = {k: c["team"]["abbreviation"] for k, c in sides.items()}
    score = {abbr[k]: int(c.get("score") or 0) for k, c in sides.items()}
    lines = game_lines(payload.get("pickcenter"))
    day = slate_date(comp["date"])
    rows = []
    for team in payload.get("boxscore", {}).get("players", []):
        code = team["team"]["abbreviation"]
        opp = abbr["away"] if code == abbr["home"] else abbr["home"]
        for block in team.get("statistics", []):
            names = block["names"]
            for a in block.get("athletes", []):
                if not a.get("stats"):
                    continue
                s = dict(zip(names, a["stats"]))
                mins = _num(s.get("MIN")) or 0.0
                if mins <= 0:
                    continue
                who = a["athlete"]
                rows.append({
                    "game_id": str(game_id), "date": day,
                    "player_id": str(who["id"]), "player": who["displayName"],
                    "key": norm_name(who["displayName"]),
                    "team": code, "opp": opp, "home": code == abbr["home"],
                    "starter": bool(a.get("starter")), "min": mins,
                    "pts": float(s["PTS"]), "reb": float(s["REB"]),
                    "ast": float(s["AST"]), "fg3m": _made(s["3PT"]),
                    "team_score": score[code], "opp_score": score[opp],
                    **lines,
                })
    return rows


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30.0, headers={"Accept": "application/json"})


async def _get(client: httpx.AsyncClient, path: str, **params) -> dict:
    """GET with two retries: over a season's worth of calls one will drop."""
    for attempt in range(3):
        try:
            r = await client.get(f"{ESPN}/{path}", params=params)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError):
            if attempt == 2:
                raise
            await asyncio.sleep(1 + attempt)
    raise AssertionError("unreachable")


async def fetch_schedule(client: httpx.AsyncClient, day: date) -> list[dict]:
    """The games on one Eastern date."""
    data = await _get(client, "scoreboard", dates=day.strftime("%Y%m%d"))
    out = []
    for ev in data.get("events", []):
        if (ev.get("season") or {}).get("type") not in SEASON_TYPES:
            continue
        comp = ev["competitions"][0]
        sides = {c["homeAway"]: c["team"]["abbreviation"] for c in comp["competitors"]}
        # The All-Star game is a regular-season event between made-up teams.
        if not set(sides.values()) <= set(TEAM_ABBR.values()):
            continue
        out.append({
            "game_id": str(ev["id"]), "date": slate_date(ev["date"]),
            "tipoff": ev["date"], "home": sides["home"], "away": sides["away"],
            "completed": bool(ev["status"]["type"].get("completed")),
            "status": ev["status"]["type"].get("name"),
        })
    return out


async def fetch_injuries(client: httpx.AsyncClient) -> dict[str, dict]:
    """``{player key: {status, team, detail}}`` for everyone on the report."""
    data = await _get(client, "injuries")
    out = {}
    for team in data.get("injuries", []):
        for i in team.get("injuries", []):
            who = i.get("athlete") or {}
            key = norm_name(who.get("displayName"))
            if not key:
                continue
            out[key] = {
                "player": who.get("displayName"),
                "team": (who.get("team") or {}).get("abbreviation"),
                "status": i.get("status"),
                "detail": (i.get("details") or {}).get("type"),
                "comment": i.get("shortComment"), "as_of": i.get("date"),
            }
    return out


async def _gather(items, fn):
    sem = asyncio.Semaphore(_MAX_CONCURRENCY)

    async def one(x):
        async with sem:
            try:
                return await fn(x)
            except Exception as e:
                logger.warning("[nba] fetch %s failed: %r", x, e)
                return None

    return await asyncio.gather(*(one(x) for x in items))


def load_history() -> pd.DataFrame:
    path = cache_path()
    if not path.exists():
        return pd.DataFrame()
    try:
        return pd.read_parquet(path)
    except Exception as e:
        logger.warning("[nba] history cache unreadable, refetching: %r", e)
        return pd.DataFrame()


def _save(df: pd.DataFrame) -> None:
    path = cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    df.to_parquet(tmp, index=False)
    tmp.replace(path)


async def update_history(through: Optional[date] = None) -> pd.DataFrame:
    """Bring the cached history up to ``through`` (default yesterday).

    A date is refetched only while it might be missing a game: from three days
    before the newest one held, which also covers a late or corrected final."""
    through = through or today() - timedelta(days=1)
    have = load_history()
    start = date(season_start(through).year - 1, 10, 1)
    if not have.empty:
        start = max(start, date.fromisoformat(have["date"].max()) - timedelta(days=3))
    days = [start + timedelta(days=i) for i in range((through - start).days + 1)]
    # July to September has no games, and is a quarter of a cold start.
    days = [d for d in days if d.month not in (7, 8, 9)]
    seen = set(have["game_id"]) if not have.empty else set()

    async with _client() as client:
        slates = await _gather(days, lambda d: fetch_schedule(client, d))
        todo = [g["game_id"] for s in slates if s for g in s
                if g["completed"] and g["game_id"] not in seen]

        async def box(gid):
            return parse_summary(gid, await _get(client, "summary", event=gid))

        rows = [r for rs in await _gather(todo, box) if rs for r in rs]
    if not rows:
        return have
    new = pd.DataFrame(rows)
    df = new if have.empty else pd.concat([have, new], ignore_index=True)
    df = df.drop_duplicates(["game_id", "player_id"], keep="last")
    df = df.sort_values(["date", "game_id"]).reset_index(drop=True)
    _save(df)
    logger.info("[nba] history: +%d games, %d total", new["game_id"].nunique(),
                df["game_id"].nunique())
    return df
