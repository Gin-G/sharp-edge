"""Replay past slates through the projection model.

    python -m sharp_edge.nba.backtest

Fits ``model.COEF`` and ``model.DISPERSION`` on last season and reports on this
one. Each date is projected from earlier games only. One thing here is better
informed than a live board: ``playing`` is who really played, where the live
board has the injury report.

There is no archive of old player-prop lines to test against, so this measures
whether the projections are good, not whether they beat FanDuel. That is what
``nba_lines`` is recorded for.
"""

from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor
from datetime import date

import numpy as np
import pandas as pd

from . import data, model

STATS = model.STATS
#: Projected minutes above which FanDuel usually posts a line.
ROTATION = 18


def _day(args) -> pd.DataFrame:
    hist, day = args
    today = hist[hist["date"] == day]
    games = [{"game_id": g, "home": r["team"] if r["home"] else r["opp"],
              "away": r["opp"] if r["home"] else r["team"]}
             for g, r in today.drop_duplicates("game_id").set_index("game_id").iterrows()]
    past = hist[hist["date"] < day]
    p = model.project(past, day, games, playing=set(today["player_id"]))
    if p.empty:
        return p
    act = today.set_index("player_id")
    p = p.join(act[[*STATS, "min", "team"]].add_prefix("act_"), how="inner")
    # Traded since his last game: the projection has him on the wrong team.
    p = p[p["act_team"] == p["team"]]
    last10 = past[past["player_id"].isin(p.index)].groupby("player_id").tail(10)
    p = p.join(last10.groupby("player_id")[list(STATS)].mean().add_prefix("l10_"))
    season = past[past["date"] >= data.season_start(date.fromisoformat(day)).isoformat()]
    p = p.join(season.groupby("player_id")[list(STATS)].mean().add_prefix("avg_"))
    return p.assign(date=day)


def replay(hist: pd.DataFrame, since: str, until: str = "9999", workers: int = 6
           ) -> pd.DataFrame:
    hist = model.with_pra(hist)
    days = sorted(d for d in hist["date"].unique() if since <= d < until)
    with ProcessPoolExecutor(workers) as ex:
        return pd.concat(ex.map(_day, [(hist, d) for d in days], chunksize=8))


def _x(df: pd.DataFrame, s: str) -> np.ndarray:
    return df[[f"{s}_{n}" for n in model.FEATURES]].to_numpy(float)


def fit(df: pd.DataFrame) -> tuple[dict, dict]:
    df = df[df["min"] >= ROTATION]
    coef, disp = {}, {}
    for s in STATS:
        x, y = _x(df, s), df[f"act_{s}"].to_numpy(float)
        # Spread grows with the mean, so weight by its inverse.
        w = 1 / np.sqrt(np.maximum(x[:, 0], 0.3))
        c, *_ = np.linalg.lstsq(x * w[:, None], y * w, rcond=None)
        coef[s] = tuple(round(float(v), 3) for v in c)
        mu = np.maximum(x @ c, 0.02)
        r2 = (y - mu) ** 2
        z = np.column_stack([mu, mu ** 2])
        d, *_ = np.linalg.lstsq(z / mu[:, None], r2 / mu, rcond=None)
        disp[s] = tuple(round(float(v), 4) for v in d)
    return coef, disp


def score(df: pd.DataFrame) -> pd.DataFrame:
    """Error against two averages anyone could use, on the
    players a book would post a line for."""
    rows = []
    for s in STATS:
        d = df[df["min"] >= ROTATION].dropna(subset=[f"avg_{s}", f"l10_{s}"])
        y = d[f"act_{s}"]
        rows.append({"stat": s, "n": len(d), "mean": y.mean(),
                     "bias": (d[f"proj_{s}"] - y).mean(),
                     "mae_model": (d[f"proj_{s}"] - y).abs().mean(),
                     "mae_last10": (d[f"l10_{s}"] - y).abs().mean(),
                     "mae_season": (d[f"avg_{s}"] - y).abs().mean(),
                     "rmse_model": ((d[f"proj_{s}"] - y) ** 2).mean() ** 0.5,
                     "rmse_last10": ((d[f"l10_{s}"] - y) ** 2).mean() ** 0.5,
                     "rmse_season": ((d[f"avg_{s}"] - y) ** 2).mean() ** 0.5})
    return pd.DataFrame(rows).set_index("stat")


def calibration(df: pd.DataFrame) -> pd.DataFrame:
    """Said versus happened, at a half-point line set near his last-10 average."""
    out = []
    for s in STATS:
        d = df[df["min"] >= ROTATION].dropna(subset=[f"l10_{s}"])
        line = np.floor(d[f"l10_{s}"]) + 0.5
        p = np.array([model.p_over(s, m, ln) for m, ln in zip(d[f"proj_{s}"], line)])
        hit = (d[f"act_{s}"] > line).to_numpy(float)
        base = hit.mean()
        for lo in np.arange(0.1, 0.9, 0.1):
            m = (p >= lo) & (p < lo + 0.1)
            if m.sum() >= 100:
                out.append({"stat": s, "said": p[m].mean(), "happened": hit[m].mean(),
                            "n": int(m.sum()), "brier": np.mean((p - hit) ** 2),
                            "brier_base": base * (1 - base)})
    return pd.DataFrame(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-update", action="store_true", help="use the cached box scores")
    args = ap.parse_args()
    hist = data.load_history() if args.no_update else asyncio.run(data.update_history())
    this = data.season_start(data.today())
    last = this.replace(year=this.year - 1)
    df = replay(hist, last.replace(month=11, day=10).isoformat())
    split = this.isoformat()
    train, test = df[df["date"] < split], df[df["date"] >= split]
    coef, disp = fit(train)
    print("COEF =", coef, "\nDISPERSION =", disp)
    model.COEF.update(coef)
    model.DISPERSION.update(disp)
    test = test.assign(**{f"proj_{s}": np.maximum(_x(test, s) @ np.array(coef[s]), 0.02)
                          for s in STATS})
    print(f"\ntest: {test['date'].min()} to {test['date'].max()}, {len(test)} player-games")
    print(score(test).round(3).to_string())
    print(calibration(test).round(3).to_string(index=False))


if __name__ == "__main__":
    main()
