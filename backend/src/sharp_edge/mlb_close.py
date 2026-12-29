"""Closing prices for the MLB card, read from the odds archive.

FanDuel pulls a market once its game starts, so a closing price can't be looked
up later. ``.github/workflows/snapshot-odds.yml`` records the board several
times a day into ``data/odds/`` and commits it; this reads a day's file back
from the public repo once that day is over.

The archive's passes run when GitHub gets round to them, so a "close" is the
last price before first pitch that was caught, typically an hour or two out.
``close_mins`` says how far out, and travels with every price.
"""

from __future__ import annotations

import io
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

import httpx
import pandas as pd

from .config import settings
from ._data import _norm
from .fanduel.odds import american_to_implied

#: An hour (UTC, next day) by which the late west-coast pass has been committed.
COMPLETE_HOUR = 12
#: After this many days a missing file is taken as never written.
GIVE_UP_DAYS = 7


def is_complete(day: date, now: Optional[datetime] = None) -> bool:
    now = now or datetime.now(timezone.utc)
    return now >= datetime.combine(day + timedelta(days=1), time(COMPLETE_HOUR), timezone.utc)


def day_prices(day: date) -> Optional[pd.DataFrame]:
    """One day's archived prices, or None if there is no file for it."""
    resp = httpx.get(f"{settings.odds_archive_url}/odds_{day.isoformat()}.parquet",
                     timeout=30, follow_redirects=True)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return pre_game(pd.read_parquet(io.BytesIO(resp.content)), day)


def pre_game(df: pd.DataFrame, day: date) -> pd.DataFrame:
    """Prices taken before first pitch of ``day``'s own game.

    Evening passes also catch tomorrow's game for the same batter, about 7% of
    rows. A slate is an Eastern day that runs until 6am.
    """
    start = pd.to_datetime(df["game_start"], utc=True).dt.tz_convert("America/New_York")
    slate = (start - pd.Timedelta(hours=6)).dt.date
    out = df[(slate == day) & (df["mins_to_start"] > 0)].copy()
    out["captured_at"] = pd.to_datetime(out["captured_at"], utc=True)
    return out.sort_values("captured_at")


def attach(legs: list[dict], made_at: str, prices: Optional[pd.DataFrame]) -> list[dict]:
    """The legs with ``close_odds`` and ``close_mins`` added, both None where no
    price was caught between the card being made and first pitch."""
    made = pd.Timestamp(made_at)
    made = made.tz_localize("UTC") if made.tzinfo is None else made
    out = []
    for leg in legs:
        got = {"close_odds": None, "close_mins": None}
        if prices is not None:
            seen = prices[(prices["batter_key"] == _norm(leg.get("batter") or ""))
                          & (prices["captured_at"] > made)]
            if len(seen):
                last = seen.iloc[-1]
                got = {"close_odds": int(last["fd_odds"]),
                       "close_mins": round(float(last["mins_to_start"]))}
        out.append({**leg, **got})
    return out


def clv(leg: dict) -> Optional[float]:
    """Points of implied probability the price gained after we took it. Positive
    means it got shorter: we had the better price.

    FanDuel only posts the "yes" side of this market, so its margin can't be
    removed. Both prices carry it, and it is about four points, so a leg needs
    roughly +4 to be a good bet, not merely more than zero.
    """
    if leg.get("close_odds") is None or leg.get("fd_odds") is None:
        return None
    return round(100 * (american_to_implied(leg["close_odds"])
                        - american_to_implied(leg["fd_odds"])), 2)


def summarise(legs: list[dict]) -> dict:
    scored = [(leg, v) for leg in legs if (v := clv(leg)) is not None]
    if not scored:
        return {"legs": 0, "mean_pts": None, "beat_close": None, "same": None,
                "median_mins": None}
    values = [v for _, v in scored]
    mins = sorted(leg["close_mins"] for leg, _ in scored)
    return {
        "legs": len(values),
        "mean_pts": round(sum(values) / len(values), 2),
        "beat_close": round(100 * sum(v > 0 for v in values) / len(values), 1),
        "same": round(100 * sum(v == 0 for v in values) / len(values), 1),
        "median_mins": mins[len(mins) // 2],
    }
