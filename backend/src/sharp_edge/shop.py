"""Compare the same bet across books: best price, arbitrage, middles.

Works on two-way quotes from anywhere. There are two sources:

    game lines   FanDuel's own board against DraftKings' lines, which ESPN's
                 public scoreboard carries. Free, no key.
    props        the Odds API slate, when ODDS_API_KEY is set.

A quote is ``{"book", "a", "b", "line"}``: the American price on each side and
the number both are at. ``a`` is the over, or the away team; ``line`` is the
total, or the away team's spread, or None for a moneyline.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from .fanduel.odds import american_to_decimal, american_to_implied

logger = logging.getLogger(__name__)

ESPN_PATH = {"nba": "basketball/nba", "nfl": "football/nfl"}


def compare(quotes: list[dict], is_total: bool) -> dict:
    """Best price a side, and whether two books leave a gap between them.

    ``is_total`` says which way a better number runs: an over wants a low
    total, while a team wants as many points as it can get."""
    quotes = [q for q in quotes if q.get("a") is not None and q.get("b") is not None]
    out: dict = {"quotes": quotes, "best_a": None, "best_b": None,
                 "arb": None, "middle": None}
    if not quotes:
        return out

    def number(q: dict, side: str) -> float:
        """How good this side's number is; higher is better."""
        if q["line"] is None:
            return 0.0
        a_side = -q["line"] if is_total else q["line"]
        return a_side if side == "a" else -a_side

    for side in ("a", "b"):
        best = max(quotes, key=lambda q: (number(q, side), american_to_decimal(q[side])))
        out[f"best_{side}"] = {"book": best["book"], "odds": best[side], "line": best["line"]}

    for qa in quotes:
        for qb in quotes:
            if qa["book"] == qb["book"]:
                continue
            cost = american_to_implied(qa["a"]) + american_to_implied(qb["b"])
            # Room between the numbers: every result in it wins both bets.
            gap = number(qa, "a") + number(qb, "b")
            if gap < 0:
                continue        # a hole both bets lose in
            if cost < 1 and (out["arb"] is None or cost < out["arb"]["cost"]):
                out["arb"] = {"a": qa["book"], "b": qb["book"], "cost": round(cost, 4),
                              "return_pct": round(100 * (1 / cost - 1), 2),
                              "stake_a_pct": round(100 * american_to_implied(qa["a"]) / cost, 1)}
            if gap > 0 and (out["middle"] is None or gap > out["middle"]["width"]):
                out["middle"] = {"a": qa["book"], "a_line": qa["line"], "a_odds": qa["a"],
                                 "b": qb["book"], "b_line": qb["line"], "b_odds": qb["b"],
                                 "width": gap,
                                 # What it costs when the middle misses, as a
                                 # share of the total staked.
                                 "miss_cost_pct": round(100 * max(0.0, 1 - 1 / cost), 2)}
    return out


# ---------------------------------------------------------------------------
# Game lines: FanDuel and DraftKings
# ---------------------------------------------------------------------------

def fanduel_game_quotes(games: list[dict], teams_of) -> dict[tuple, dict]:
    """``{(away, home, market): quote}`` from a FanDuel board's ``games``."""
    out = {}
    for g in games:
        teams = teams_of(g.get("event"))
        if not teams or len(g.get("runners") or []) != 2:
            continue
        away_name = g["event"].split(" @ ", 1)[0].strip().lower()
        a = b = None
        for r in g["runners"]:
            name = (r.get("name") or "").strip().lower()
            if name.startswith("over") or name.startswith(away_name):
                a = r
            else:
                b = r
        if a is None or b is None:
            continue
        line = None if g["market"] == "moneyline" else a.get("handicap")
        out[(*teams, g["market"])] = {"book": "fanduel", "a": a["odds"], "b": b["odds"],
                                      "line": line}
    return out


def espn_game_quotes(events: list[dict], abbr=lambda t: t) -> dict[tuple, dict]:
    """``{(away, home, market): quote}`` from ESPN's scoreboard.

    ESPN calls the latest price "close" before the game as well as after."""
    from .nba.data import game_lines
    out = {}
    for ev in events:
        comp = ev["competitions"][0]
        if ev["status"]["type"].get("state") != "pre":
            continue
        g = game_lines([o for o in comp.get("odds") or [] if o])
        if not g:
            continue
        sides = {c["homeAway"]: abbr(c["team"]["abbreviation"]) for c in comp["competitors"]}
        book = (g.get("line_book") or "").lower().replace(" ", "")
        spread = g["spread_close"]
        for market, line, a, b in (
            ("moneyline", None, g["ml_away_close"], g["ml_home_close"]),
            ("spread", None if spread is None else -spread,
             g["spread_away_odds_close"], g["spread_home_odds_close"]),
            ("total", g["total_close"], g["over_odds_close"], g["under_odds_close"]),
        ):
            if a is None or b is None or (market != "moneyline" and line is None):
                continue
            out[(sides["away"], sides["home"], market)] = {
                "book": book, "a": int(a), "b": int(b), "line": line}
    return out


async def _fanduel_games(sport: str) -> tuple[list[dict], object, Optional[str]]:
    if sport == "nba":
        from .config import settings
        from .nba import data, odds
        got = await odds.cached_board(data.today(), settings.fanduel_state)
        return (got["board"].games if got["board"] else []), odds.teams_of, got["error"]
    from .nfl import screen
    from .nfl.names import event_teams
    screen.warm_async()
    board = screen.get_cached()
    return (board.games if board else []), event_teams, (
        None if board else "the NFL board is still building")


#: ESPN's NFL codes that differ from nflverse's, which the NFL board uses.
_NFL_ESPN = {"LAR": "LA", "WSH": "WAS"}


async def game_lines_by_book(sport: str) -> dict:
    """Every upcoming game line at FanDuel and at ESPN's book, side by side."""
    async def espn() -> list[dict]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.get(
                f"https://site.api.espn.com/apis/site/v2/sports/{ESPN_PATH[sport]}/scoreboard")
            r.raise_for_status()
            return r.json().get("events", [])

    (games, teams_of, error), events = await asyncio.gather(
        _fanduel_games(sport), espn(), return_exceptions=False)
    fd = fanduel_game_quotes(games, teams_of)
    other = espn_game_quotes(
        events, (lambda t: _NFL_ESPN.get(t, t)) if sport == "nfl" else (lambda t: t))
    rows = []
    for key in sorted(set(fd) | set(other)):
        away, home, market = key
        quotes = [q for q in (fd.get(key), other.get(key)) if q]
        rows.append({"away": away, "home": home, "market": market,
                     **compare(quotes, is_total=market == "total")})
    return {"sport": sport, "rows": rows, "error": error,
            "books": sorted({q["book"] for r in rows for q in r["quotes"]})}


# ---------------------------------------------------------------------------
# Props: every book on the Odds API slate
# ---------------------------------------------------------------------------

def compare_slate(slate: dict) -> list[dict]:
    """Shop every two-sided prop on ``{book: {market: {player: entry}}}``."""
    grouped: dict[tuple, list[dict]] = {}
    names: dict[tuple, dict] = {}
    for book, markets in slate.items():
        if book == "_meta":
            continue
        for market, players in markets.items():
            for key, e in players.items():
                k = (market, key)
                names.setdefault(k, {"player": e["player"], "event": e.get("event"),
                                     "start": e.get("event_start")})
                grouped.setdefault(k, []).append(
                    {"book": book, "a": e.get("over"), "b": e.get("under"),
                     "line": e.get("line")})
    rows = [{"market": k[0], **names[k], **compare(q, is_total=True)}
            for k, q in grouped.items() if len(q) > 1]
    return [r for r in rows if len(r["quotes"]) > 1]
