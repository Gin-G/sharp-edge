"""The day's NBA board: every FanDuel player line, our number, and the picks.

**A raw gap between projection and line is mostly our ignorance.** On the first
board (2026-12-23, 747 lines) the largest gaps were all players stepping into
an absent teammate's job: Adem Bona's rebounds at 6.5 against our 3.8 with
Philadelphia short of big men. FanDuel knew his role had changed; a box-score
average could not.

So the market is allowed to set each player's role. His lines together imply
how far tonight is from his usual (``role``: 1.2 is a fifth more of everything)
and our projection is scaled by that before it is compared. What is left is
one of his stats priced out of step with the others, which is something his
own averages do have a view on.

That reasoning has not been tested against results, because nobody archives
old prop lines. Every line is recorded so it can be (tracking.py), and until
then the picks are recorded as unproven.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Optional


from ..bundle import betslip_url
from ..config import settings
from ..fanduel.odds import american_to_decimal, american_to_implied
from ..oddsapi.props import two_way_devig
from . import data, model, odds

logger = logging.getLogger(__name__)

MARKET_LABEL = {"pts": "Points", "reb": "Rebounds", "ast": "Assists",
                "fg3m": "Threes", "pra": "Pts+Reb+Ast"}
#: Markets that vote on a player's role. PRA is left out: it is their sum.
ROLE_MARKETS = ("pts", "reb", "ast", "fg3m")
MIN_ROLE_MARKETS = 3
#: Beyond this the market is describing a different player from the one in the
#: box scores, and we have nothing to add.
MAX_ROLE_SHIFT = 1.35

#: Points of probability over the no-vig price. Below the floor it is noise;
#: above the ceiling something is wrong with our number.
MIN_EDGE_PTS = 8.0
MAX_EDGE_PTS = 15.0
MIN_ODDS, MAX_ODDS = -200, 200
CARD_LEGS = 2

RULED_OUT = {"Out", "Doubtful", "Suspension"}


@dataclass
class Board:
    day: str
    rows: list[dict] = field(default_factory=list)
    games: list[dict] = field(default_factory=list)
    injuries: list[dict] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    odds_age: Optional[int] = None
    odds_error: Optional[str] = None
    built_at: float = 0.0
    recorded: bool = False


def _roles(rows: list[dict]) -> None:
    """Set ``role`` and the role-adjusted probability on each player's rows."""
    by_player: dict[str, list[dict]] = {}
    for r in rows:
        by_player.setdefault(r["key"], []).append(r)
    for mine in by_player.values():
        num = den = votes = 0.0
        for r in mine:
            if r["market"] not in ROLE_MARKETS:
                continue
            implied = model.market_mean(r["market"], r["p_market"], r["line"])
            a, b = model.DISPERSION[r["market"]]
            # Weight by how much one game says about the mean: points say more
            # about a player's role than made threes do.
            w = r["projection"] / (a + b * r["projection"])
            num, den, votes = num + w * implied / r["projection"], den + w, votes + 1
        role = num / den if votes >= MIN_ROLE_MARKETS and den > 0 else None
        for r in mine:
            r["role"] = round(role, 3) if role else None
            r["adjusted"] = round(r["projection"] * role, 2) if role else None
            r["p_adj"] = (round(model.p_over(r["market"], r["projection"] * role, r["line"]), 4)
                          if role else None)


def _judge(r: dict) -> None:
    """The side we lean to, what it is worth, and why it isn't a pick."""
    r.update(side=None, p_side=None, edge_pts=None, ev=None, odds=None,
             pick=False, reason=None)
    if r["p_adj"] is None:
        r["reason"] = "too few lines to read his role"
        return
    over = r["p_adj"] >= r["p_market"]
    p = r["p_adj"] if over else 1 - r["p_adj"]
    fair = r["p_market"] if over else 1 - r["p_market"]
    price = r["over"] if over else r["under"]
    r.update(side="OVER" if over else "UNDER", p_side=round(p, 4), odds=price,
             edge_pts=round(100 * (p - fair), 1),
             ev=round(p * american_to_decimal(price) - 1, 4),
             implied_p=round(american_to_implied(price), 4),
             fd_selection_id=r["over_selection_id"] if over else r["under_selection_id"])
    if r["injury"]:
        r["reason"] = f"listed {r['injury'].lower()}"
    elif not 1 / MAX_ROLE_SHIFT <= r["role"] <= MAX_ROLE_SHIFT:
        r["reason"] = "role has changed too much"
    elif r["edge_pts"] < MIN_EDGE_PTS:
        r["reason"] = "edge too small"
    elif r["edge_pts"] > MAX_EDGE_PTS:
        r["reason"] = "edge too big to believe"
    elif not MIN_ODDS <= price <= MAX_ODDS:
        r["reason"] = "price out of range"
    elif r["ev"] <= 0:
        r["reason"] = "doesn't beat the vig"
    else:
        r["pick"] = True


def price(lines: list, proj, injuries: dict) -> tuple[list[dict], list[str]]:
    """Join FanDuel's lines to projections. ``proj`` is ``model.project``'s."""
    by_key = {r["key"]: r for r in proj.to_dict("records")} if len(proj) else {}
    rows, unmatched = [], set()
    for ln in lines:
        p = by_key.get(ln.key)
        fair = two_way_devig(ln.over, ln.under)
        teams = odds.teams_of(ln.event)
        # Priced in a game his last team isn't playing in: traded, or a
        # namesake. Either way the projection isn't about this player.
        if p is None or fair is None or not teams or p["team"] not in teams:
            unmatched.add(ln.player)
            continue
        mu = float(p[f"proj_{ln.market}"])
        rows.append({
            "player": ln.player, "key": ln.key, "player_id": p.get("player_id"),
            "team": p["team"], "opp": p["opp"], "home": bool(p["home"]),
            "market": ln.market, "line": ln.line, "over": ln.over, "under": ln.under,
            "projection": round(mu, 2), "minutes": round(float(p["min"]), 1),
            "p_model": round(model.p_over(ln.market, mu, ln.line), 4),
            "p_market": fair["p_over"], "overround": fair["overround"],
            "vacated_min": round(float(p["vacated_min"]), 1),
            "injury": (injuries.get(ln.key) or {}).get("status"),
            "event": ln.event, "tipoff": ln.kickoff, "fd_event_id": ln.event_id,
            "fd_market_id": ln.market_id, "over_selection_id": ln.over_selection,
            "under_selection_id": ln.under_selection,
        })
    _roles(rows)
    for r in rows:
        _judge(r)
    # One pick a player: his points and his PRA are the same bet twice.
    best: dict[str, dict] = {}
    for r in sorted((r for r in rows if r["pick"]), key=lambda r: -r["edge_pts"]):
        if r["key"] in best:
            r["pick"], r["reason"] = False, "another line on him is better"
        else:
            best[r["key"]] = r
    return rows, sorted(unmatched)


def card(picks: list[dict]) -> list[dict]:
    """The day's parlay: the likeliest picks to land, one a game."""
    legs, games = [], set()
    for r in sorted(picks, key=lambda r: -r["p_side"]):
        if r["fd_event_id"] in games:
            continue
        legs.append(r)
        games.add(r["fd_event_id"])
        if len(legs) == CARD_LEGS:
            return legs
    return []


async def build_board(day: Optional[date] = None, force: bool = False) -> Board:
    day = day or data.today()
    async with data._client() as client:
        hist, slate, inj, fd = await asyncio.gather(
            data.update_history(), data.fetch_schedule(client, day),
            data.fetch_injuries(client),
            odds.cached_board(day, settings.fanduel_state, force=force))
    if hist.empty:
        raise RuntimeError("no NBA box scores available")
    board = Board(day=day.isoformat(), odds_age=fd["age_seconds"], odds_error=fd["error"],
                  built_at=time.time())
    newest = hist.drop_duplicates("player_id", keep="last")
    ids = {(k, t): i for k, t, i in zip(newest["key"], newest["team"], newest["player_id"])}
    out = {ids[(k, v["team"])] for k, v in inj.items()
           if v["status"] in RULED_OUT and (k, v["team"]) in ids}
    proj = await asyncio.to_thread(model.project, hist, board.day, slate, out)
    if not proj.empty:
        proj = proj.reset_index()
    fdb = fd["board"]
    if fdb is not None:
        board.rows, board.unmatched = price(fdb.lines, proj, inj)
        board.games = fdb.games
    playing = {t for g in slate for t in (g["home"], g["away"])}
    board.injuries = sorted(({"key": k, **v} for k, v in inj.items() if v["team"] in playing),
                            key=lambda i: (i["team"], i["status"] or ""))
    return board


# ---------------------------------------------------------------------------
# Cache and background build, the same shape as nfl/screen.py
# ---------------------------------------------------------------------------

_state: dict = {"board": None, "running": False, "started_at": None, "last_error": None}
_lock = threading.Lock()
_TTL_SECONDS = 600
#: A build is 75 FanDuel requests and anyone can ask for one, so ``force`` only
#: reaches this far.
_FORCE_SECONDS = 60


def _current() -> Optional[Board]:
    """The cached board, unless it is a previous day's."""
    b = _state["board"]
    return b if b is not None and b.day == data.today().isoformat() else None


get_cached = _current


def warm_status() -> dict:
    b = _current()
    return {
        "warming": _state["running"], "has_cache": b is not None,
        "date": b.day if b else None,
        "age_seconds": round(time.time() - b.built_at) if b else None,
        "elapsed_seconds": round(time.time() - _state["started_at"], 1)
        if _state["running"] else None,
        "last_error": _state["last_error"],
    }


def warm_async(force: bool = False) -> None:
    """Start a build if the board is missing, stale or ``force``d."""
    ttl = _FORCE_SECONDS if force else _TTL_SECONDS
    with _lock:
        b = _current()
        if _state["running"] or (b and time.time() - b.built_at < ttl):
            return
        _state.update(running=True, started_at=time.time(), last_error=None)

    def run():
        try:
            _state["board"] = asyncio.run(build_board(force=force))
        except Exception as e:
            logger.exception("[nba] board build failed")
            # httpx's timeouts have no message of their own.
            _state["last_error"] = str(e) or type(e).__name__
        finally:
            _state["running"] = False

    threading.Thread(target=run, name="nba-warm", daemon=True).start()


def as_payload(board: Board) -> dict:
    picks = sorted((r for r in board.rows if r["pick"]), key=lambda r: -r["edge_pts"])
    legs = card(picks)
    dec = 1.0
    p = 1.0
    for r in legs:
        dec *= american_to_decimal(r["odds"])
        p *= r["p_side"]
    return {
        "date": board.day, "rows": board.rows, "picks": picks,
        "card": {"legs": legs, "decimal_odds": round(dec, 2) if legs else None,
                 "p": round(p, 4) if legs else None, "betslip_url": betslip_url(legs)},
        "games": board.games, "injuries": board.injuries, "unmatched": board.unmatched,
        "rules": {"min_edge_pts": MIN_EDGE_PTS, "max_edge_pts": MAX_EDGE_PTS},
        "labels": MARKET_LABEL,
        "odds": {"age_seconds": board.odds_age, "error": board.odds_error},
        "built_at": board.built_at,
    }
