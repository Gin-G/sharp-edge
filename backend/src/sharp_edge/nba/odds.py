"""FanDuel's public NBA prop board.

The same unauthenticated JSON the NFL board reads (see ``nfl/odds.py``), and
the same ``Line``. What differs is the tab names, the market codes, and that
FanDuel lists simulated "NBA" games between real club names beside the real
ones, as "BOS Celtics (CURSE) @ LA Lakers (TAAPZ)". Those are dropped by
requiring both names to be exactly a club's.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

import httpx

from ..fanduel.client import DEFAULT_HEADERS, FD_API_KEY
from ..nfl.names import norm_name
from ..nfl.odds import FD_SBAPI_BASE, Line, _american
from .data import TEAM_ABBR, slate_date

logger = logging.getLogger(__name__)

PROP_TABS = ("player-points", "player-rebounds", "player-assists",
             "player-threes", "player-combos")

#: FanDuel letters each player's market (PLAYER_D_TOTAL_POINTS); the letter is
#: a slot, not a tier.
_SLOT = re.compile(r"^PLAYER_[A-Z]_")
MARKETS = {
    "TOTAL_POINTS": "pts",
    "TOTAL_REBOUNDS": "reb",
    "TOTAL_ASSISTS": "ast",
    "TOTAL_MADE_3_POINT_FIELD_GOALS": "fg3m",
    "TOTAL_POINTS_+_REB_+_AST": "pra",
}
GAME_MARKETS = {
    "MONEY_LINE": "moneyline",
    "MATCH_HANDICAP_(2-WAY)": "spread",
    "TOTAL_POINTS_(OVER/UNDER)": "total",
}
_SIDE = re.compile(r"\s+(?:Over|Under)\s*$", re.IGNORECASE)
_MAX_CONCURRENCY = 5


@dataclass
class Board:
    lines: list[Line] = field(default_factory=list)
    games: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)


def teams_of(name: Optional[str]) -> Optional[tuple[str, str]]:
    """``(away, home)`` abbreviations, or None if this isn't a real game."""
    if not name or " @ " not in name:
        return None
    away, home = (s.strip() for s in name.split(" @ ", 1))
    a, h = TEAM_ABBR.get(away), TEAM_ABBR.get(home)
    return (a, h) if a and h else None


def parse_events(payload: dict, day: date) -> list[dict]:
    out = []
    for eid, ev in (payload.get("attachments", {}).get("events", {}) or {}).items():
        teams = teams_of(ev.get("name"))
        start = ev.get("openDate")
        if not teams or not start or slate_date(start) != day.isoformat():
            continue
        out.append({"event_id": str(eid), "name": ev["name"], "kickoff": start,
                    "away": teams[0], "home": teams[1]})
    return sorted(out, key=lambda e: e["kickoff"])


def absorb(board: Board, ev: dict, m: dict) -> None:
    """Fold one market into the board if it is a full-game line we price."""
    if m.get("marketStatus") not in (None, "OPEN"):
        return
    mt = m.get("marketType") or ""
    runners = [r for r in m.get("runners") or []
               if r.get("runnerStatus") in (None, "ACTIVE") and _american(r) is not None]
    if mt in GAME_MARKETS:
        board.games.append({
            "market": GAME_MARKETS[mt], "fd_market_id": m.get("marketId"),
            "fd_event_id": ev["event_id"], "event": ev["name"],
            "away": ev["away"], "home": ev["home"], "tipoff": ev["kickoff"],
            "runners": [{
                "name": r.get("runnerName"), "odds": _american(r),
                "side": (r.get("result") or {}).get("type"),
                "handicap": r.get("handicap"),
                "fd_selection_id": r.get("selectionId"),
            } for r in runners],
        })
        return
    if not _SLOT.match(mt):
        return
    market = MARKETS.get(_SLOT.sub("", mt))
    if not market:
        return
    ln: Optional[Line] = None
    for r in runners:
        if r.get("handicap") is None:
            continue
        if ln is None:
            player = _SIDE.sub("", r.get("runnerName") or "").strip()
            ln = Line(market=market, player=player, key=norm_name(player),
                      line=float(r["handicap"]), market_id=m.get("marketId"),
                      sgm=bool(m.get("sgmMarket")), event_id=ev["event_id"],
                      event=ev["name"], kickoff=ev["kickoff"])
        if (r.get("result") or {}).get("type") == "UNDER":
            ln.under, ln.under_selection = _american(r), r.get("selectionId")
        else:
            ln.over, ln.over_selection = _american(r), r.get("selectionId")
    if ln is not None:
        board.lines.append(ln)


async def fetch_board(day: date, state: str = "CO", transport=None) -> Board:
    base = FD_SBAPI_BASE.format(state=state.lower())
    async with httpx.AsyncClient(headers=DEFAULT_HEADERS, timeout=30.0,
                                 transport=transport) as client:
        async def get(path: str, **params) -> dict:
            r = await client.get(f"{base}/{path}", params={**params, "_ak": FD_API_KEY})
            r.raise_for_status()
            return r.json()

        events = parse_events(await get(
            "content-managed-page", page="CUSTOM", customPageId="nba",
            pbHorizontal="false", timezone="America/New_York"), day)
        board = Board(events=events)
        sem = asyncio.Semaphore(_MAX_CONCURRENCY)

        async def one(ev, tab):
            async with sem:
                try:
                    data = await get("event-page", eventId=ev["event_id"], tab=tab)
                except (httpx.HTTPError, ValueError) as e:
                    logger.warning("[fd-nba] event %s tab %s: %r", ev["event_id"], tab, e)
                    return ev, []
                return ev, list((data.get("attachments", {}).get("markets") or {}).values())

        results = await asyncio.gather(*(one(e, t) for e in events for t in PROP_TABS))
    seen: set = set()
    for ev, markets in results:
        for m in markets:
            if m.get("marketId") not in seen:
                seen.add(m.get("marketId"))
                absorb(board, ev, m)
    return board


_cache: dict = {"board": None, "day": None, "at": 0.0}
_TTL_SECONDS = 300


async def cached_board(day: date, state: str = "CO", force: bool = False) -> dict:
    """``{"board", "age_seconds", "error"}``. A failed refresh serves the last
    good board for the same day: an old price beats a blank one."""
    now, error = time.time(), None
    same_day = _cache["day"] == day
    if force or not same_day or now - _cache["at"] > _TTL_SECONDS:
        try:
            _cache.update(board=await fetch_board(day, state), day=day, at=now)
            same_day = True
        except Exception as e:
            logger.warning("[fd-nba] board fetch failed: %r", e)
            error = str(e) or type(e).__name__
    return {"board": _cache["board"] if same_day else None,
            "age_seconds": round(now - _cache["at"]) if same_day else None,
            "error": error}
