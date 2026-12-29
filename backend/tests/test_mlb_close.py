"""Closing prices on the MLB card."""

import json
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from sharp_edge import mlb_close, tracking
from test_tracking import _SUMMARY, _legs, tracked_db  # noqa: F401  (fixture)

DAY = date(2026, 9, 1)


def _row(who, odds, captured, start="2026-09-01T23:05:00Z"):
    at, first = (datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (captured, start))
    return {"batter_key": who, "fd_odds": odds, "captured_at": captured,
            "game_start": start, "mins_to_start": (first - at).total_seconds() / 60}


def _prices(*rows):
    return mlb_close.pre_game(pd.DataFrame(rows), DAY)


def test_the_close_is_the_last_price_before_first_pitch():
    prices = _prices(
        _row("jose ramirez", -200, "2026-09-01T15:00:00+00:00"),
        _row("jose ramirez", -230, "2026-09-01T22:35:00+00:00"),
        _row("jose ramirez", -900, "2026-09-01T23:30:00+00:00"),       # under way
        # The evening pass caught tomorrow's game instead.
        _row("jose ramirez", -150, "2026-09-01T22:50:00+00:00", "2026-09-02T23:05:00Z"),
    )
    [leg] = mlb_close.attach([{"batter": "José Ramírez", "fd_odds": -200}],
                             "2026-09-01 14:00:00", prices)
    assert (leg["close_odds"], leg["close_mins"]) == (-230, 30)
    assert mlb_close.clv(leg) == pytest.approx(3.03, abs=0.01)         # 66.67% -> 69.70%


def test_a_west_coast_game_after_midnight_utc_belongs_to_the_slate():
    prices = _prices(_row("a b", -200, "2026-09-02T01:30:00+00:00", "2026-09-02T02:10:00Z"))
    assert len(prices) == 1


def test_a_price_from_before_the_card_is_not_its_close():
    prices = _prices(_row("a b", -200, "2026-09-01T15:00:00+00:00"))
    [leg] = mlb_close.attach([{"batter": "A B", "fd_odds": -210}],
                             "2026-09-01T16:00:00+00:00", prices)
    assert leg["close_odds"] is None and mlb_close.clv(leg) is None


def test_a_day_is_read_only_once_its_last_pass_is_in():
    at = datetime(2026, 9, 2, 11, 59, tzinfo=timezone.utc)
    assert not mlb_close.is_complete(DAY, at)
    assert mlb_close.is_complete(DAY, at + timedelta(minutes=1))


def test_closes_are_added_once_and_leave_the_pick_alone(tracked_db, monkeypatch):  # noqa: F811
    day = date.today() - timedelta(days=5)
    calls = []

    def prices(d):
        calls.append(d)
        start = f"{day.isoformat()}T23:05:00Z"
        far = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()   # after created_at
        return pd.DataFrame([{**_row("batter 111", -170, far, start), "mins_to_start": 40.0}]
                            ).assign(captured_at=lambda x: pd.to_datetime(x["captured_at"], utc=True))

    monkeypatch.setattr(mlb_close, "day_prices", prices)
    tracking.freeze_parlay(day, _legs(111, 222), _SUMMARY)
    assert tracking.record_closes() == {"cards": 1, "failed": 0}
    assert tracking.record_closes() == {"cards": 0, "failed": 0} and calls == [day]
    legs = tracking.get_parlay(day)["legs"]
    assert [(l["fd_odds"], l["close_odds"]) for l in legs] == [(-150, -170), (-150, None)]

    rec = tracking.parlay_track_record()
    assert rec["clv"] == {"legs": 1, "mean_pts": 2.96, "beat_close": 100.0, "same": 0.0,
                          "median_mins": 40}
    assert [l["clv"] for l in rec["parlays"][0]["legs"]] == [2.96, None]
    json.dumps(rec)


def test_an_unreachable_archive_is_retried_later(tracked_db, monkeypatch):  # noqa: F811
    def down(d):
        raise OSError("no network")
    day = date.today() - timedelta(days=5)
    tracking.freeze_parlay(day, _legs(111), _SUMMARY)
    monkeypatch.setattr(mlb_close, "day_prices", down)
    assert tracking.record_closes() == {"cards": 0, "failed": 1}
    monkeypatch.setattr(mlb_close, "day_prices", lambda d: None)
    assert tracking.record_closes()["cards"] == 0            # may still be committed
    monkeypatch.setattr(mlb_close, "GIVE_UP_DAYS", 4)
    assert tracking.record_closes()["cards"] == 1            # never will be
    assert tracking.parlay_track_record()["clv"]["legs"] == 0
