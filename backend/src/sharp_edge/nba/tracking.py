"""Record every NBA line FanDuel posts, and settle it against the box score.

Prop prices can't be fetched once the game starts, so the whole board is kept,
not only the picks. That answers questions the picks can't: whether the model
beats the closing price anywhere, whether the role adjustment in screen.py
helps, and where the edge floor should sit.

A pick is fixed the first time it is recommended. Its price against the close
is its closing line value, the earliest sign of whether picks are any good:
it needs weeks to mean something, where wins and losses need a season.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..db.base import iso_utc
from ..fanduel.odds import american_to_decimal
from ..oddsapi.props import two_way_devig
from . import data, screen

logger = logging.getLogger(__name__)

#: Days after which a game with no box score is taken as postponed.
GIVE_UP_DAYS = 4


def _now() -> str:
    return iso_utc(datetime.now(timezone.utc))


def _utc(iso: str) -> str:
    return iso_utc(datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc))


def to_rows(board: screen.Board, now: str) -> list[dict]:
    rows = []
    for r in board.rows:
        pick = r["pick"]
        rows.append({
            "pick_date": board.day, "player_key": r["key"], "market": r["market"],
            "player": r["player"], "player_id": r["player_id"], "team": r["team"],
            "event": r["event"], "tipoff": _utc(r["tipoff"]),
            "open_line": r["line"], "open_over": r["over"], "open_under": r["under"],
            "line": r["line"], "over_odds": r["over"], "under_odds": r["under"],
            "projection": r["projection"], "p_model": r["p_model"], "p_adj": r["p_adj"],
            "p_market": r["p_market"],
            "pick_side": r["side"] if pick else None,
            "pick_line": r["line"] if pick else None,
            "pick_odds": r["odds"] if pick else None,
            "pick_p": r["p_side"] if pick else None,
            "pick_edge": r["edge_pts"] if pick else None,
            "picked_at": now if pick else None,
        })
    return rows


async def record(db, board: screen.Board) -> None:
    """Write the board, once per build. Games already under way are left alone:
    FanDuel keeps quoting them live, and those aren't pre-game prices."""
    if board.recorded:
        return
    now = _now()
    rows = [r for r in to_rows(board, now) if r["tipoff"] > now]
    if not rows:
        return
    board.recorded = True
    try:
        await db.upsert_nba_lines(rows, now)
        upcoming = {(r["player_key"], r["market"]) for r in rows}
        legs = screen.card([r for r in board.rows
                            if r["pick"] and (r["key"], r["market"]) in upcoming])
        if legs:
            await db.set_nba_card(board.day, [(r["key"], r["market"]) for r in legs])
    except Exception:
        board.recorded = False
        raise


def grade(side: Optional[str], line: Optional[float], actual: float) -> Optional[str]:
    if side is None or line is None:
        return None
    if actual == line:
        return "PUSH"
    return "WIN" if (actual > line) == (side == "OVER") else "LOSS"


async def settle(db) -> dict:
    """Settle every unsettled line whose box score is in."""
    today = data.today()
    pending = await db.list_nba_lines(until=today.isoformat(), unsettled_only=True)
    if not pending:
        return {"settled": 0, "waiting": 0}
    hist = await data.update_history(through=today)
    first = min(r["pick_date"] for r in pending)
    h = hist[hist["date"] >= first] if not hist.empty else hist
    # By id: two players can share a name, and one can change teams.
    box = {(r["date"], r["player_id"]): r for r in h.to_dict("records")}
    final = {(r["date"], r["team"]) for r in box.values()}
    give_up = (today - timedelta(days=GIVE_UP_DAYS)).isoformat()

    done = []
    for r in pending:
        b = box.get((r["pick_date"], str(r["player_id"])))
        if b is not None:
            actual = (b["pts"] + b["reb"] + b["ast"] if r["market"] == "pra"
                      else b[r["market"]])
            result = grade(r["pick_side"], r["pick_line"], actual)
        elif (r["pick_date"], r["team"]) in final or r["pick_date"] <= give_up:
            # He didn't play, or the game didn't happen: the bet is void.
            actual, result = None, "VOID" if r["pick_side"] else None
        else:
            continue
        done.append({**r, "actual": actual, "result": result})
    await db.settle_nba_lines(done, _now())
    return {"settled": len(done), "waiting": len(pending) - len(done),
            "picks": sum(1 for r in done if r["result"])}


def _clv(r: dict) -> Optional[float]:
    """Points of probability the pick gained by the close, or None when the
    line itself moved and the two prices aren't for the same bet."""
    if r["line"] != r["pick_line"]:
        return None
    close = two_way_devig(r["over_odds"], r["under_odds"])
    if not close:
        return None
    # The no-vig chance when it was picked, against the no-vig chance now.
    then = r["pick_p"] - r["pick_edge"] / 100
    return round(100 * (close["p_over" if r["pick_side"] == "OVER" else "p_under"] - then), 2)


def _tally(rows: list[dict]) -> dict:
    w = sum(r["result"] == "WIN" for r in rows)
    lost = sum(r["result"] == "LOSS" for r in rows)
    units = sum(american_to_decimal(r["pick_odds"]) - 1 if r["result"] == "WIN" else -1
                for r in rows if r["result"] in ("WIN", "LOSS"))
    n = w + lost
    return {"picks": len(rows), "wins": w, "losses": lost,
            "pushes": sum(r["result"] == "PUSH" for r in rows),
            "voids": sum(r["result"] == "VOID" for r in rows),
            "pending": sum(r["result"] is None for r in rows),
            "hit_rate": round(100 * w / n, 1) if n else None,
            "expected": round(100 * sum(r["pick_p"] for r in rows
                                        if r["result"] in ("WIN", "LOSS")) / n, 1) if n else None,
            "units": round(units, 2), "roi": round(100 * units / n, 1) if n else None}


def _card(day: str, legs: list[dict]) -> dict:
    results = [r["result"] for r in legs]
    dec = 1.0
    for r in legs:
        # A void or pushed leg drops out of the parlay at even money back.
        if r["result"] not in ("VOID", "PUSH"):
            dec *= american_to_decimal(r["pick_odds"])
    if "LOSS" in results:
        result = "LOSS"
    elif None in results:
        result = None
    else:
        result = "WIN" if "WIN" in results else "VOID"
    return {"date": day, "result": result, "decimal_odds": round(dec, 2),
            "legs": [{k: r[k] for k in ("player", "team", "market", "pick_side",
                                        "pick_line", "pick_odds", "actual", "result")}
                     for r in legs]}


def _line_accuracy(rows: list[dict]) -> Optional[dict]:
    """Every settled line, picked or not: whose probability was closer, ours
    or the closing price's? Lower Brier is better."""
    scored = [r for r in rows if r["actual"] is not None and r["actual"] != r["line"]
              and r["p_adj"] is not None and r["p_market"] is not None]
    if not scored:
        return None
    def brier(field):
        return round(sum((r[field] - (r["actual"] > r["line"])) ** 2
                         for r in scored) / len(scored), 4)
    return {"lines": len(scored), "market": brier("p_market"),
            "model": brier("p_model"), "adjusted": brier("p_adj")}


async def track_record(db, since: Optional[str] = None) -> dict:
    since = since or data.season_start(data.today()).isoformat()
    rows = await db.list_nba_lines(since=since)
    picks = [r for r in rows if r["picked_at"]]
    for r in picks:
        r["clv"] = _clv(r)
    clv = [r["clv"] for r in picks if r["clv"] is not None and r["settled_at"]]
    by_market, by_side, cards = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in picks:
        by_market[r["market"]].append(r)
        by_side[r["pick_side"]].append(r)
        if r["on_card"]:
            cards[r["pick_date"]].append(r)
    parlays = [_card(d, legs) for d, legs in sorted(cards.items(), reverse=True)]
    won = [c for c in parlays if c["result"] == "WIN"]
    settled = [c for c in parlays if c["result"] in ("WIN", "LOSS")]
    return {
        "since": since, "overall": _tally(picks),
        "by_market": {k: _tally(v) for k, v in by_market.items()},
        "by_side": {k: _tally(v) for k, v in by_side.items()},
        "clv": {"picks": len(clv), "mean_pts": round(sum(clv) / len(clv), 2) if clv else None,
                "beat_close": round(100 * sum(c > 0 for c in clv) / len(clv), 1) if clv else None},
        "cards": {"won": len(won), "settled": len(settled),
                  "units": round(sum(c["decimal_odds"] for c in won) - len(settled), 2),
                  "recent": parlays[:30]},
        "lines": _line_accuracy(rows),
        "recent": picks[:200],
    }
