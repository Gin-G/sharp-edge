"""What the other books charge for the bets we are already suggesting.

A whole slate costs one credit per market per game: about 80 for the NFL's four
yardage markets and touchdowns, 45 for an NBA night, against a free month of
500. Our picks only touch a few of those, so this asks for exactly the
(game, market) pairs a pick is in. That is 10 to 16 credits a check, and one
check a slate fits the month.

Checks are asked for, never automatic: prices matter in the minutes before a bet
is placed, and a page load that spent credits would let anyone empty the month.

Each response carries every player in that game and market, not only ours, so
the arbitrage scan over the lot is free.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import httpx

from ..config import settings
from ..fanduel.odds import american_to_decimal, american_to_implied
from ..nfl.names import event_teams, norm_name
from .cache import configured
from .client import (NBA_MARKETS, NFL_MARKETS, QUOTA_FLOOR, SPORT_NBA, SPORT_NFL,
                     _MAX_CONCURRENCY, OddsAPI, OddsAPIError, OddsAPIQuotaExhausted)
from .props import _merge, parse_event

logger = logging.getLogger(__name__)

#: A second press inside this gets the first one's answer.
COOLDOWN_SECONDS = 120
#: Past this an arbitrage has usually been closed, so none is shown.
ARB_MAX_AGE_SECONDS = 600
#: How much worse a price may be, in implied probability, and still be the
#: better bet at a better number. Half a yard is worth about this; half a
#: rebound is worth more.
NUMBER_WORTH = 0.01


def _nba_teams(name: Optional[str]):
    from ..nba.odds import teams_of
    return teams_of(name)


_SPORTS: dict[str, tuple[str, dict, Callable]] = {
    "nba": (SPORT_NBA, NBA_MARKETS, _nba_teams),
    "nfl": (SPORT_NFL, NFL_MARKETS, event_teams),
}
SPORTS = tuple(_SPORTS)

_state: dict[str, dict] = {}
_locks: dict[str, asyncio.Lock] = {}


def _when(stamp: Optional[str]) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _same_start(a: Optional[str], b: Optional[str]) -> bool:
    """The same meeting, not the next night's rematch."""
    x, y = _when(a), _when(b)
    return bool(x and y and abs(x - y) < timedelta(hours=12))


def current_picks(sport: str) -> Optional[list[dict]]:
    """The board's picks whose game hasn't started. None if it isn't built."""
    if sport == "nba":
        from ..nba import screen
        board = screen.get_cached()
        rows = [r for r in board.rows if r["pick"]] if board else None
        start = "tipoff"
    else:
        from ..nfl import card, screen
        board = screen.get_cached()
        rows = card.suggestions(board.props) if board else None
        start = "kickoff"
    if rows is None:
        return None
    now = datetime.now(timezone.utc)
    out = []
    for r in rows:
        t = _when(r.get(start))
        if t and t > now and r.get("side"):
            out.append({k: r.get(k) for k in
                        ("player", "key", "team", "market", "line", "side", "odds", "event")}
                       | {"start": r[start]})
    return out


def _pairs(sport: str, picks: list[dict]) -> dict[tuple, dict]:
    """``{teams: {"start", "markets"}}``: the games to ask about."""
    _, markets, teams_of = _SPORTS[sport]
    theirs = {ours: key for key, ours in markets.items()}
    out: dict[tuple, dict] = {}
    for p in picks:
        teams, market = teams_of(p["event"]), theirs.get(p["market"])
        if teams and market:
            out.setdefault(teams, {"start": p["start"], "markets": set()})["markets"].add(market)
    return out


def cost(sport: str, picks: list[dict]) -> int:
    return sum(len(g["markets"]) for g in _pairs(sport, picks).values())


async def check(sport: str, picks: list[dict], transport=None) -> None:
    """Spend the credits: read every book's price in the picks' games."""
    async with _locks.setdefault(sport, asyncio.Lock()):
        st = _state.setdefault(sport, {"slate": {}, "checked_at": 0.0,
                                       "credits_left": None, "error": None})
        if time.time() - st["checked_at"] < COOLDOWN_SECONDS:
            return
        api_sport, markets, teams_of = _SPORTS[sport]
        games = _pairs(sport, picks)
        if not games:
            return
        try:
            api = OddsAPI(settings.odds_api_key, books=settings.odds_api_books_list,
                          transport=transport)
            async with httpx.AsyncClient(timeout=api._timeout, transport=transport) as client:
                events = await api.fetch_events(client, api_sport)      # free
                jobs = []
                for ev in events:
                    g = games.get(teams_of(f"{ev['away']} @ {ev['home']}"))
                    if g and _same_start(g["start"], ev["commence"]):
                        jobs.append((ev["id"], sorted(g["markets"])))
                sem = asyncio.Semaphore(_MAX_CONCURRENCY)

                async def one(event_id: str, wanted: list[str]) -> dict:
                    async with sem:
                        try:
                            api._check_quota()
                            return await api.fetch_event_props(client, api_sport, event_id, wanted)
                        except OddsAPIQuotaExhausted:
                            return {}

                payloads = await asyncio.gather(*(one(*j) for j in jobs))
        except (OddsAPIError, httpx.HTTPError) as e:
            # The key travels in the URL, so an httpx error is named, not quoted.
            logger.warning("[odds-api] %s picks: %s", sport, type(e).__name__)
            st["error"] = "Couldn't reach the odds feed. Try again in a minute."
            return
        slate: dict = {}
        for p in payloads:
            if p:
                _merge(slate, parse_event(p, markets, norm_name))
        st["credits_left"] = api.remaining
        if slate:
            missed = len(games) - sum(1 for p in payloads if p)
            st.update(slate=slate, checked_at=time.time(), error=(
                f"{missed} of {len(games)} games had no prices back." if missed else None))
        elif api.remaining is not None and api.remaining <= QUOTA_FLOOR:
            st["error"] = "This month's odds credits are used up."
        else:
            st["error"] = "No prices came back for these games yet."


def _better(side: str, quote: dict, than: dict) -> bool:
    """Is ``quote`` the better bet: a better number or price, and not at the
    other's expense?"""
    if quote["line"] is None or than["line"] is None:
        return False
    gain = (than["line"] - quote["line"]) * (1 if side == "OVER" else -1)
    dearer = american_to_implied(quote["odds"]) - american_to_implied(than["odds"])
    if gain == 0:
        return dearer < 0
    return gain > 0 and dearer <= NUMBER_WORTH


def price_picks(slate: dict, picks: list[dict]) -> list[dict]:
    """Each pick with every book's number on its side, and who beats FanDuel."""
    rows = []
    for p in picks:
        quotes = {}
        for book, markets in slate.items():
            e = (markets.get(p["market"]) or {}).get(p["key"])
            odds = e and e["over" if p["side"] == "OVER" else "under"]
            if odds is not None and odds != "" and _same_start(e.get("event_start"), p["start"]):
                quotes[book] = {"line": e["line"], "odds": odds}
        base = quotes.get("fanduel") or {"line": p["line"], "odds": p["odds"]}
        best = None
        if base["odds"] is not None:
            better = [b for b, q in quotes.items()
                      if b != "fanduel" and _better(p["side"], q, base)]
            sign = -1 if p["side"] == "OVER" else 1
            best = max(better, default=None, key=lambda b: (
                sign * quotes[b]["line"], american_to_decimal(quotes[b]["odds"])))
        rows.append({**p, "quotes": quotes, "best": best})
    return rows


def arbs(slate: dict) -> tuple[list[dict], int]:
    """Props where the over at one book and the under at another both win money,
    and how many props were looked at. Games under way are left out."""
    from ..shop import compare_slate
    now = datetime.now(timezone.utc)
    rows = [r for r in compare_slate(slate) if (t := _when(r["start"])) and t > now]
    out = []
    for r in rows:
        a = r["arb"]
        if not a:
            continue
        by = {q["book"]: q for q in r["quotes"]}
        out.append({
            "player": r["player"], "market": r["market"], "event": r["event"],
            "over": {"book": a["a"], "line": by[a["a"]]["line"], "odds": by[a["a"]]["a"]},
            "under": {"book": a["b"], "line": by[a["b"]]["line"], "odds": by[a["b"]]["b"]},
            "return_pct": a["return_pct"], "over_stake_pct": a["stake_a_pct"]})
    return sorted(out, key=lambda r: -r["return_pct"]), len(rows)


def as_payload(sport: str, can_check: bool) -> dict:
    picks = current_picks(sport) or []
    st = _state.get(sport) or {}
    age = time.time() - st["checked_at"] if st.get("checked_at") else None
    fresh = age is not None and age < ARB_MAX_AGE_SECONDS
    found, compared = arbs(st["slate"]) if fresh else ([], 0)
    return {
        "sport": sport, "configured": configured(),
        "can_check": can_check and configured(), "cost": cost(sport, picks),
        "credits_left": st.get("credits_left"), "error": st.get("error"),
        "age_seconds": round(age) if age is not None else None,
        "books": [b for b in settings.odds_api_books_list if b in (st.get("slate") or {})],
        "rows": price_picks(st.get("slate") or {}, picks),
        "arbs": found if fresh else None, "props_compared": compared,
    }
