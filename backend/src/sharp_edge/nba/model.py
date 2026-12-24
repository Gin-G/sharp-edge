"""Per-player NBA stat projections and the chance each clears a line.

A projection is expected minutes times a per-minute rate, both recency
weighted, then adjusted for two things known before tip-off:

    opponent    how much of the stat this defence allows against the league
    vacated     the share of the team's usual output in this stat that belongs
                to teammates who are out tonight

The team's implied points were tried as a third and dropped: with these two in
the model they made last season's error worse, not better. When a star sits
the market lowers his team's total while his teammates' numbers go up.

How much each adjustment counts is fitted, not assumed: ``COEF`` comes from
2025-26 and was tested on 2026-27 (EXPERIMENTS_NBA.md). ``project`` only ever
reads games before the date it is given, and the live board and the backtest
both call it, so what was measured is what is served.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Iterable, Optional

import numpy as np
import pandas as pd

STATS = ("pts", "reb", "ast", "fg3m", "pra")

#: Half-lives, in games the player appeared in.
MIN_HALF_LIFE = 4.0
RATE_HALF_LIFE = 20.0
#: Minutes of league-average play mixed into every rate.
RATE_PRIOR_MIN = 15.0
#: Games of league-average defence mixed into every opponent factor.
OPP_PRIOR_GAMES = 12.0
#: Fewer games than this in the last ``RECENT_DAYS`` days and there is no projection.
MIN_GAMES = 5
RECENT_DAYS = 45
MAX_GAMES = 82
#: A teammate counts as vacating minutes if he averages at least this many and
#: has played for the team within ``ROTATION_DAYS``.
ROTATION_MIN = 12.0
ROTATION_DAYS = 21

FEATURES = ("base", "opp", "vac")

#: Fitted on 2025-26 by backtest.py: base, opponent, vacated.
COEF: dict[str, tuple[float, float, float]] = {
    "pts": (0.901, 1.353, 0.504), "reb": (0.933, 0.982, 0.315),
    "ast": (0.911, 1.264, 0.463), "fg3m": (0.929, 0.835, 0.340),
    "pra": (0.911, 1.378, 0.445),
}
#: Variance of the actual around the projection: a*mu + b*mu^2.
DISPERSION: dict[str, tuple[float, float]] = {
    "pts": (3.6799, -0.0392), "reb": (1.2501, 0.0207), "ast": (1.2168, 0.0100),
    "fg3m": (1.0540, 0.0759), "pra": (3.9607, -0.0375),
}


def with_pra(df: pd.DataFrame) -> pd.DataFrame:
    if "pra" not in df.columns:
        df = df.assign(pra=df["pts"] + df["reb"] + df["ast"])
    return df


def _team_games(hist: pd.DataFrame) -> pd.DataFrame:
    """One row per team per game."""
    return hist.groupby(["game_id", "date", "team", "opp"],
                        as_index=False)[list(STATS)].sum()


def player_form(hist: pd.DataFrame, as_of: str) -> pd.DataFrame:
    """Recency-weighted minutes and rates for everyone active lately."""
    recent = (pd.Timestamp(as_of) - pd.Timedelta(days=RECENT_DAYS)).date().isoformat()
    active = hist.loc[hist["date"] >= recent, "player_id"].value_counts()
    keep = active.index[active >= MIN_GAMES]
    h = hist[hist["player_id"].isin(keep)].sort_values(["player_id", "date"])
    # 0 for the most recent game, 1 for the one before.
    age = h.groupby("player_id").cumcount(ascending=False).to_numpy()
    h, age = h[age < MAX_GAMES], age[age < MAX_GAMES]
    wm = 0.5 ** (age / MIN_HALF_LIFE)
    wr = 0.5 ** (age / RATE_HALF_LIFE)
    mins = h["min"].to_numpy(float)
    work = pd.DataFrame({"player_id": h["player_id"].to_numpy(), "wm": wm,
                         "wm_min": wm * mins, "wm_min2": wm * mins ** 2, "wr_min": wr * mins,
                         **{f"wr_{s}": wr * h[s].to_numpy(float) for s in STATS}})
    a = work.groupby("player_id").sum()
    out = pd.DataFrame(index=a.index)
    out["min"] = a["wm_min"] / a["wm"]
    out["min_sd"] = np.sqrt((a["wm_min2"] / a["wm"] - out["min"] ** 2).clip(lower=0))
    league_min = hist["min"].sum()
    for s in STATS:
        league = hist[s].sum() / league_min
        out[f"rate_{s}"] = ((a[f"wr_{s}"] + league * RATE_PRIOR_MIN)
                            / (a["wr_min"] + RATE_PRIOR_MIN))
    last = h.groupby("player_id").tail(1).set_index("player_id")
    out["team"], out["last_date"] = last["team"], last["date"]
    out["player"], out["key"] = last["player"], last["key"]
    out["games"] = active.reindex(out.index)
    return out


def _opponent_factors(tg: pd.DataFrame, season_from: str) -> dict[str, pd.Series]:
    """``{stat: series by defence}``, 1.0 being league average."""
    cur = tg[tg["date"] >= season_from]
    out = {}
    for s in STATS:
        league = cur[s].mean()
        a = cur.groupby("opp")[s].agg(["sum", "count"])
        out[s] = ((a["sum"] + league * OPP_PRIOR_GAMES)
                  / (a["count"] + OPP_PRIOR_GAMES) / league)
    return out


def project(hist: pd.DataFrame, as_of: str, games: Iterable[dict],
            out: Iterable[str] = (), playing: Optional[set] = None) -> pd.DataFrame:
    """Projections for everyone on the slate.

    ``games`` carry ``home``, ``away`` and ``game_id``. ``out`` is the ids of
    players ruled out. The backtest passes ``playing`` instead: who actually
    took the floor.
    """
    hist = with_pra(hist)
    hist = hist[hist["date"] < as_of]
    games = list(games)
    if hist.empty or not games:
        return pd.DataFrame()
    form = player_form(hist, as_of)
    tg = _team_games(hist)
    d = pd.Timestamp(as_of)
    season_from = f"{d.year if d.month >= 10 else d.year - 1}-10-01"
    opp_f = _opponent_factors(tg, season_from)

    sides = {}
    for g in games:
        for team, opp, home in ((g["home"], g["away"], True), (g["away"], g["home"], False)):
            sides[team] = {"opp": opp, "home": home, "game_id": g.get("game_id")}

    f = form[form["team"].isin(sides)].copy()
    rot_from = (d - pd.Timedelta(days=ROTATION_DAYS)).date().isoformat()
    gone = ~f.index.isin(playing) if playing is not None else f.index.isin(set(out))
    vac = f[gone & (f["min"] >= ROTATION_MIN) & (f["last_date"] >= rot_from)]
    missing = {s: (vac["min"] * vac[f"rate_{s}"]).groupby(vac["team"]).sum() for s in STATS}
    made = tg.sort_values("date").groupby("team").tail(15).groupby("team")[list(STATS)].mean()
    f["vacated_min"] = f["team"].map(vac.groupby("team")["min"].sum()).fillna(0.0)
    f = f[~gone].copy()
    # The first week of a season: nobody has MIN_GAMES yet.
    if f.empty:
        return pd.DataFrame()
    f["opp"] = f["team"].map(lambda t: sides[t]["opp"])
    f["home"] = f["team"].map(lambda t: sides[t]["home"])
    f["game_id"] = f["team"].map(lambda t: sides[t]["game_id"])
    for s in STATS:
        base = f["min"] * f[f"rate_{s}"]
        opp = f["opp"].map(opp_f[s]).fillna(1.0) - 1
        gap = f["team"].map(missing[s] / made[s]).fillna(0.0).astype(float)
        x = (base, base * opp, base * gap)
        for name, col in zip(FEATURES, x):
            f[f"{s}_{name}"] = col
        f[f"proj_{s}"] = sum(c * col for c, col in zip(COEF[s], x)).clip(lower=0.02)
    return f


# ---------------------------------------------------------------------------
# Probability
# ---------------------------------------------------------------------------

@lru_cache(maxsize=20000)
def _p_at_most(k: int, mu: float, var: float) -> float:
    """P(X <= k), negative binomial (Poisson when var <= mu)."""
    if k < 0:
        return 0.0
    if var <= mu * 1.001:
        return min(1.0, sum(math.exp(i * math.log(mu) - mu - math.lgamma(i + 1))
                            for i in range(k + 1)))
    r = mu * mu / (var - mu)
    lp, lq = math.log(r / (r + mu)), math.log(mu / (r + mu))
    return min(1.0, sum(math.exp(math.lgamma(i + r) - math.lgamma(r) - math.lgamma(i + 1)
                                 + r * lp + i * lq) for i in range(k + 1)))


def p_over(stat: str, mu: float, line: float) -> float:
    """Chance of finishing over ``line``, given he plays.

    On a whole-number line this is the chance given it doesn't push, which is
    what a two-way price quotes."""
    a, b = DISPERSION[stat]
    mu = round(max(mu, 0.02), 3)
    var = round(a * mu + b * mu * mu, 3)
    over = 1 - _p_at_most(math.floor(line), mu, var)
    if line != int(line):
        return over
    under = _p_at_most(int(line) - 1, mu, var)
    return over / (over + under) if over + under > 0 else 0.5


def market_mean(stat: str, p: float, line: float) -> float:
    """The projection at which ``p_over`` agrees with a price."""
    lo, hi = 0.02, max(4 * line, 5.0)
    for _ in range(30):
        mid = (lo + hi) / 2
        if p_over(stat, mid, line) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2
