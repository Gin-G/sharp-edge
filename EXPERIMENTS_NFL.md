# Experiments — NFL props

Running log for the football side, in the same spirit as `EXPERIMENTS.md`: what
was tried, what the numbers said, and what shipped as a result.

The NFL screen was built in the week before the 2026 season, so almost
everything here is measured on history or on the live week-1 board rather than
on settled picks of our own. That is the main caveat on all of it, and the
first thing that changes as weeks settle.

---

## What the board is trying to do

The owner's rule, as stated: **if the projection is more than 10 yards above
the Vegas line that's an over, more than 10 below it's an under; receptions
2-3 either way; TDs are probability against the price.**

That rule is what shipped. One thing had to change about *how it is measured*,
and it is the single most important finding here.

---

## Finding 1 — the projections are shrunk, and the raw rule reads that as signal

`nfl_projections` is trained on squared error, so like any such model it
regresses toward the mean. A betting line does not. Fitting projection on line
across the live week-1 board:

| market | correlation | slope | residual sd | mean raw gap |
|---|---|---|---|---|
| passing yards | 0.810 | **1.918** | 29.0 | −31.5 |
| receiving yards | 0.711 | **0.588** | 10.1 | −3.7 |
| receptions | 0.641 | **0.546** | 0.9 | −0.5 |
| rushing yards | 0.792 | **0.776** | 13.8 | −1.2 |

The correlations are high, so the two are measuring the same thing — but none
of the slopes is 1. A slope of 0.59 means the projection understates every
player with a big line and overstates every player with a small one, *purely
as an artefact*.

Read raw, the rule therefore fires like this on week 1:

- **87% of quarterbacks read UNDER.** Deshaun Watson projected 12.4 against a
  178.5 line.
- Every UNDER is a star with a high line: Lamb (76.5), Smith-Njigba (82.5),
  Jefferson (73.5), Nacua (90.5), Gibbs (82.5), Bijan (78.5).
- Every OVER is a backup with a low line: Colby Parkinson (22.5), Woody Marks
  (28.5), Chris Rodriguez (33.5).

That is a portfolio of "fade every good player, back every backup", and it is
not what the rule was meant to express.

**Shipped:** `model.calibrate_to_market` refits the projection→line
relationship every week from that week's own board, and the signal is measured
on the **residual** — how far a player sits from where a projection normally
sits for a line that size. On the same board that takes quarterbacks from 87%
UNDER to 39%, and receiving yards from 63% to 54%. The names that survive are
ones with a role story behind them (Kyle Pitts, Pittman, a holdout back)
rather than just a large number.

Both numbers are on every row in the UI — `raw_gap` and `residual` — and
`raw_signal` is stored next to `signal` so the two rules can be compared on
settled results instead of on this argument.

---

## Finding 2 — how well "clears line X" can be predicted at all

`scripts/calibrate_nfl.py`, one logistic per market taking the line itself as
a feature. Train 2015-2022, test 2023-2025, strict `shift(1)` on every trailing
feature.

| market | test n | AUC | log-loss vs base | worst calibration bucket |
|---|---|---|---|---|
| receptions | 79,888 | 0.9044 | 0.361 vs 0.626 | 3.8 pts |
| rushing yards | 48,510 | 0.8981 | 0.360 vs 0.607 | 1.9 pts |
| receiving yards | 109,846 | 0.8516 | 0.443 vs 0.635 | 2.4 pts |
| passing yards | 10,592 | 0.8105 | 0.531 vs 0.682 | **4.8 pts** |
| anytime TD | 11,422 | 0.7284 | 0.454 vs 0.507 | 6.9 pts (understates) |

Two things to take from this.

**`gap_std` beats `gap` everywhere except passing yards.** The season-to-date
estimate carries roughly 20-40x the coefficient of the trailing-4 one. Recent
form matters much less than the way the market talks about players suggests.

**Passing yards is the one market that is overconfident.** It reads 77.5%
where the outcome is 72.8% and 87.6% where it is 82.7% — 4-5 points hot right
through the range a bet would come from. Every other market misses by under 2
and errs *low*, which is the safe direction. Overstating inflates EV, the
parlay and the Kelly stake at once, so **passing yards ships priced and
displayed but excluded from card selection** (`model.BETTABLE`).

---

## Finding 3 — a Platt correction does not pay for itself

Tried, because 4-5 points of overconfidence on passing yards is worth trying to
fix. Hold the season before the test block out of the fit, refit the model's own
log-odds on it, apply to the test years:

| market | worst bucket, trained through 2022 | held out + Platt |
|---|---|---|
| receiving yards | 1.6 pts | 2.3 pts (correction discarded) |
| receptions | 1.9 pts | 3.7 pts (correction discarded) |
| rushing yards | 1.9 pts | 1.3 pts (a = 1.011 — an identity) |
| passing yards | 4.8 pts | 4.4 pts |

Two of four end up worse, the one clear improvement is a 1% scaling, and
passing yards stays bad either way. **The extra season of training data is
worth more than the recalibration.** Kept behind `--platt`, off by default,
with the table in the script so nobody re-runs the experiment by accident.

---

## Finding 4 — the moneyline is efficient; don't bet it

nflverse carries real closing moneylines, so this one needs no proxy. 2,884
regular-season games, 2015-2025, ties dropped, devigged at a median overround
of 2.7%:

| line says | games | actually won |
|---|---|---|
| 16.3% | 60 | 20.0% |
| 25.5% | 222 | 20.3% |
| 35.3% | 380 | 36.3% |
| 44.8% | 442 | 42.8% |
| 55.6% | 483 | 55.5% |
| 64.8% | 590 | 61.7% |
| 74.9% | 496 | 75.8% |
| 84.7% | 191 | 86.9% |

Calibrated at every level. Flat-stake ROI at the real closing prices: always
home **−5.01%**, always away **−2.41%**, always favourite **−2.90%**, always
underdog **−4.52%** — i.e. everything loses roughly the vig.

**Shipped:** the Games tab lists moneyline, spread and total as context for the
prop board and makes no picks. Beating this needs a model genuinely better than
the market's and we do not have one.

---

## Finding 5 — anytime TD is a field market and must not be devigged like a price

A game's anytime-TD quotes sum to about **399%**. The first instinct is to call
that a 300% margin and normalise it away. That is wrong: roughly four different
players score in an NFL game, so most of that sum is real. Normalising each
game's field to the model's own total halved every fair price and turned the
whole board into a false double-digit edge — Mack Hollins at +900 showed as a
+14 point edge.

**Shipped:** the model is shifted in log-odds until *its* total matches the
book's, so both sides carry the same unknown margin, and the comparison reads
only the disagreement about **which** players score. `price_td` therefore
returns **no EV and no Kelly** — a dollar figure computed from a margin-inflated
probability would read positive across most of the board and would be believed.

A plain Poisson on the trailing TD rate was also tried and rejected: over 39,450
player-weeks `1 − exp(−λ)` reads 54.2% on its top bucket and delivers 39.6%
(ratio 0.73), because a touchdown rate is mostly noise and needs shrinking. The
logistic does that shrinking.

---

## Bugs worth remembering

**Volume defaulting to zero.** The projections carry no carries or attempts, and
`logvol` is the second-largest coefficient in every yardage model. Left empty it
read a starting back as a player with no touches: James Cook's over came back at
1%, which priced as an **86% edge** on the under. Volume is now derived from the
estimate at league-average efficiency (4.3 yds/carry, 7.0 yds/attempt, 11.5
yds/reception). The same bug in the TD path was passing receptions as *touches*,
which put Derrick Henry 40 points below the market.

**The model answers a different question from the price.** It gives
P(actual > L | the player's mean is X). A book does not set L at the mean —
yardage is right-skewed — so feeding an estimate equal to the line returns about
37%, not 50%, and every market tilts under. Fixed by `probability_offset`, which
centres the board's log-odds on the market's.

A two-parameter fit was the obvious version and it collapsed: ten days out
FanDuel quotes essentially every main prop at −114/−114, so the devigged market
probability is exactly 0.500 on every row, the slope fits to zero, and the whole
board flattens to 0.500. An offset has no such failure mode.

---

## Finding 6 — the projections mislabelled every suffixed veteran as a rookie

Noticed on the week-1 board: James Cook projected for 21.3 rushing yards and
Travis Etienne 20.9, both starting backs. Not low — wrong.

The tell was `prediction_type`. Both came back `rookie_prior`, meaning the
engine had no history for them and fell back to draft capital run through a
positional curve. Cross-referencing the whole board against nflverse 2025, ten
players with real history were typed `rookie_prior`, and **all ten are name
normalisation failures**:

| player | 2025 | projected |
|---|---|---|
| James Cook III | 1,621 rush yds, 17 g | 18.8 |
| Travis Etienne Jr. | 1,107 rush yds, 17 g | 18.5 |
| Kyle Pitts Sr. | 928 rec yds, 17 g | 0.0 rec |
| Michael Pittman Jr. | 784 rec yds, 17 g | 0.7 rec |
| Aaron Jones Sr. | 548 rush yds, 12 g | 17.3 |
| Brian Robinson Jr. | 400 rush yds, 17 g | 15.5 |
| Tre' Harris | 324 rec yds, 16 g | 0.6 rec |
| Audric Estimé | 198 rush yds, 5 g | 12.8 |
| David Sills V | 191 rec yds, 12 g | 0.6 rec |
| Gardner Minshew II | 4 g | 0.2 |

Eight generational suffixes, one apostrophe, one accent.

**Cause.** `PlayerPredictor._predict_one` looked history up with

```python
self.history["player_display_name"].str.contains(player_name, case=False)
```

nflverse stores names *without* suffixes ("Travis Etienne"); rosters keep them
("Travis Etienne Jr."). Asking whether the stored name **contains** the roster
name is false in that direction, so the player's entire history came back
empty. There was no `player_id` branch on that lookup at all. `features.is_rookie`
had the same containment bug, with an id branch that didn't save it.

Two lesser faults rode along: the pattern was interpreted as a **regex**, so the
dots in "A.J. Brown" matched any character; and substring matching lets a short
name collide with a longer one.

**Fixed upstream** in `nfl-data-py` — match on `player_id` first, then on an
exact normalised name, using the `utils.normalize_player_name` helper that
already existed in that repo and strips exactly these suffixes. Verified against
2024-25 nflverse: all eight suffixed players recover their history (33-38 games
each), unsuffixed players are unchanged.

**Guarded here too**, because sharp-edge cannot control when NFL-API recomputes.
A `rookie_prior` row is a positional prior with no player-specific information
in it, so differencing it against a line measures the prior's distance from the
market rather than anything about the player. Those rows are now priced and
displayed but never fire (`screen.PRIOR_ONLY_TYPES`), and the ones held back are
reported in `held_prior_only` so a stale upstream table is visible instead of
silent. That guard is correct for genuine rookies on its own terms.

**How much it mattered.** 9 of 67 signals came from these players — including
three of the top seven and the single strongest pick on the board (James Cook
UNDER at −43.2). Every held-back row was an UNDER, which is the direction the
bug necessarily pushes: a prior sits far below a starter's line. Any NFL result
recorded before this date should be treated as contaminated.

---

## Finding 7 — a short line is where the model is least trustworthy, both ways

The first card the screen produced was **Mack Hollins over 8.5 receiving yards**
and **Malik Davis over 13.5 rushing yards**. Sorted by edge, the entire top of
the board was backups on short lines. The correlation was almost perfect:

| player | line | projection | ratio | "edge" |
|---|---|---|---|---|
| Mack Hollins | 8.5 | 33.3 | 3.92x | +28.2 |
| Malik Davis | 13.5 | 44.2 | 3.27x | +26.7 |
| Corey Kiner | 8.5 | 26.7 | 3.14x | +25.6 |
| Tyler Higbee | 14.5 | 36.3 | 2.50x | +20.0 |
| RJ Harvey | 18.5 | 45.2 | 2.44x | +21.5 |

The edge was ranking on the projection/line ratio, which is not a measure of
value. **A short line is the book saying the role is uncertain** — WR5, a
committee back, someone easing back from injury — and role is precisely what
the projection does not model. It carries no snap share and no depth chart; it
is a season-long rate for a nominal starter. So on a short line the two numbers
are answering different questions and the gap measures our ignorance.

The first version of this guard covered only the under, on the reasoning that
an under at a short line is a bet on a player being inactive. That was right as
far as it went and missed that **the failure is symmetric**: the over at a short
line is a bet against a role risk we cannot see, which is the same ignorance
pointed the other way.

Two supporting measurements. On held-out 2023-25 the model is *overconfident*
exactly here, and only here:

| line | receiving: predicted / actual | rushing: predicted / actual |
|---|---|---|
| ≤ 10 | 68.1% / **65.0%** | 64.8% / **61.7%** |
| 10-20 | 51.6% / 52.6% | 49.8% / 51.0% |
| 20-30 | 37.1% / 39.7% | 34.4% / 37.3% |
| 30-50 | 25.5% / 26.9% | 24.1% / 25.7% |
| 50-100 | 15.1% / 13.1% | 14.6% / 12.7% |

Every other bucket errs low. And on the live board the median suggestion sat at
1.39x projection/line with the 90th percentile at 2.44x, so the failures were
all in the tail.

**Shipped:** `card.MIN_LINE` (20 yards, 2.5 receptions, 175 passing yards)
refuses both sides below the bar, and `card.MAX_PROJECTION_RATIO` (2.0) catches
the same failure at higher lines. Both are priors, and both are exactly what
the track record is for.

---

## Tracking, from week 1

Nothing above can be settled by argument, so everything is now recorded.

**What gets recorded.** Every row clearing the thresholds is a *suggestion* and
is written to `nfl_picks` with its price, model probability, edge and
projection. The *card* is the best two, one per game, frozen in `nfl_cards`. The
split is deliberate: a two-leg card produces two settled outcomes a week, which
would take a season to say anything, while the suggestions produce a dozen.

**When.** The freeze happens on the board's read path, and both writes are
idempotent, so the week is captured by the first page view or the daily cron —
whichever comes first. That matters more than in baseball: an NFL line moves all
week and FanDuel pulls each market at kickoff, so a card re-derived on Monday is
made of whichever games had not started.

**Settlement** is a separate daily pass against nflverse actuals — the same
source the model is calibrated on, because settling on one source and fitting on
another is how a track record quietly stops meaning anything. A player with no
row is VOID, not LOSS; voids and pushes leave the denominator.

**Reported as hit rate *and* ROI, always together.** That pairing is the single
most useful thing the baseball side learned: the retired batter screen hit 64.8%
and lost money, because its median price was -260 against a 72% break-even.

---

## Open — what should replace the guesses

**`SHRINK_PRESEASON = 0.25` / `SHRINK_INSEASON = 0.50` are priors, not
measurements.** They exist because a preseason projection of 21.8 rushing yards
for a starting back is a statement about August role uncertainty, and the
market's 74.5 is a statement about Sunday — we are not entitled to a 49-point
edge over the book on that question. Fitting them properly needs settled weeks
paired with the line that was posted at the time. **Nothing like the MLB odds
archive exists for football yet, and building it is the first thing to do.**

**Every selection threshold is a prior.** `MIN_EDGE_PTS` (3.0), the higher
`UNDER_MIN_EDGE_PTS` (6.0), `MIN_LINE`, `MAX_PROJECTION_RATIO` and both shrink
factors were all chosen from reasoning plus one live board, not from settled
results. They are now recorded per pick, so each becomes testable after a month:
split the track record by side to test the under bar, by line size to test
`MIN_LINE`, by edge bucket to test the floor.

**Projections are only scored by us.** `/projections/accuracy` on NFL-API
returns `no_data` for every season, so the model has never been scored
prospectively. Scoring 2025 week 18 by hand against nflverse actuals (n=332)
gave projection MAE 12.03 vs trailing-4's 15.94 on receiving yards — about 25%
skill, with a small negative bias — which is genuinely good, but it is one week.
Running NFL-API's `score_projections` job would replace that with a real record.

## Finding 8 — the projections describe last season's roles, and it is half the board

Raised from the board rather than the code: the Jaguars.

Travis Etienne carried 260 times for 1,107 yards for Jacksonville in 2025 and is
now in New Orleans. Bhayshul Tuten is RB1 on the 2026 depth chart
(`depth_team: 1`) and FanDuel prices him at 50.5 rushing yards. We project him
**16.9**, and suggest the under — because 16.9 is what he did as a rookie behind
Etienne. His backup Chris Rodriguez Jr. projects **51.4**, off a season in
*Washington*, and we suggest the over.

| | 2025 | 2025 rate | 2026 projection | line |
|---|---|---|---|---|
| Tuten | JAX, 83 car / 307 yds, behind Etienne | 20.5/g | 16.9 | 50.5 |
| Rodriguez | **WAS**, 112 car / 500 yds | 41.7/g | 51.4 | 33.5 |

**Two mechanical causes, both in the engine.**

The depth-rank multiplier is applied to `fanduel_fantasy_points` and to nothing
else (`predict.py:626`) — never to the component stats that a prop settles on.
And it only ever scales *down* (`if role_mult < 1.0`), so RB1 is x1.00: a player
inheriting a vacated role keeps his backup-rate projection, while the man he
replaced keeps a starter's. Promotion is unmodelled by construction.

**It is not one row.** Comparing our projected ordering against the market's
line ordering within each team and market, the live week-1 board had 66 inverted
teammate pairs and **20 of 41 suggestions on one side of one**:

| team | we fade | we back |
|---|---|---|
| DEN | Waddle 53.5 | Pat Bryant 23.5 |
| HOU | Montgomery 54.5 | Woody Marks 29.5 |
| TB | Egbuka 52.5 | Cade Otton 28.5 |
| MIN | Addison 42.5 | Jauan Jennings 22.5 |
| JAX | Tuten 50.5 | Rodriguez 33.5 |

Always the same shape: fade the market's lead man, back his backup, in pairs.

**Flagged, not filtered, and that is the whole point.** These rows are wrong for
a reason we can articulate, but nobody has measured whether they *lose*. Two
things could be true — the market's role read is right and we are donating, or
the market overprices name recognition on a lead back and the backup really is
live. Dropping them would remove the only evidence that could settle it. So
`screen.flag_role_conflicts` marks both sides, the flag rides along in each
pick's `metrics`, and the track record splits on it. After a few weeks the
question is answered with results.

*(Dec 2026: tested over six week 1s and not worth shipping. See "Offseason role
change and coaching", at the end.)*

**The real fix is upstream and is not a filter.** The projection needs a view of
what a player is *going to* do, not only what he has done — offseason role
change, depth chart, and coaching scheme. Jacksonville is the example again:
Liam Coen is the new head coach, and his Tampa Bay backfield usage is a better
prior for how Tuten gets used than Tuten's own 2025 snaps behind Etienne.
NFL-API already stores coach analytics (`coach_season_analytics`,
`/coaches/{name}/tendencies`) that could feed this. That is the next iteration,
driven by week-1 actuals rather than by argument.

## Finding 9 — matchup, but only opponent-adjusted, and only three markets

The share model fixed bias but not correlation, so the next question was
whether the defence a receiver faces carries the information that would.

**Raw allowed-per-game does not, and the reason is the finding.** It measures
who a defence happened to draw as much as how it played: face three elite tight
ends and it looks terrible, face three backups and it looks elite. Shipped
first in that form — tight ends only, because it was the one position where raw
moved anything.

**Compare every player against himself instead.** For each player-game against
a defence, the baseline is that player's production over all his *other* games
that season, and the game scores as a ratio; average those weighted by baseline
volume and opponent quality cancels. Leave-one-out is load-bearing — a season
average that includes the scored game leaks the answer into its own baseline.

Four week-1 samples (2022-25), prior season only. The bar is MAE improving in
at least three of four seasons: correlation alone is not enough, since a metric
can shuffle ranks without getting closer.

| market | MAE wins | corr wins | shipped |
|---|---|---|---|
| TE receiving yards | **4/4** | 3/4 | yes |
| RB receiving yards | **4/4** | 3/4 | yes |
| RB receptions | **3/4** | 3/4 | yes |
| TE receptions | 2/4 | 3/4 | no |
| RB rushing yards | 2/4 | 2/4 | no |
| WR (any market) | 0-2/4 | 0-1/4 | no |

The headline is not the tight-end gain, it is that adjusting **unlocked
running-back receiving**, which raw did not justify (2/4 seasons) and adjusted
does (4/4). Unweighted leave-one-out is slightly *worse* than raw, which is the
argument for the volume weighting rather than a free parameter.

**TE receptions was shipped in the first pass and has been removed** — it wins
correlation 3/4 but MAE only 2/4, and the bar is both.

**Wide receiver fails everywhere.** Yards allowed to WR is spread across a
defence's whole secondary and a team's whole receiving corps, so it says almost
nothing about the matchup one receiver faces. What would is a shadow-coverage
assignment — which corner travels with him and whether he is any good — and
nflverse publishes no such field. That is a missing data source, not a formula
to fix. **Rushing fails for a plainer reason:** the factor is built from
receiving yards allowed, which is a statement about pass defence.

**Coverage scheme is a null result.** Man/zone is published (49% of snaps
classified) and a receiver's own man-vs-zone yards per target is computable, but
regressed for sample size the adjustment spans 0.977 to 1.015 and changed MAE by
0.03 yards across 763 player-weeks. Not wired in.

*(Removed Dec 2026: no gain over 2026 weeks 1-16. See "The tight-end bias
was ten players" at the end.)*

Shipped as `nfl/matchup.py`, clamped to 0.75-1.30, touching 112 rows on the live
week-1 board across 28 distinct factors. Only the prior-season form is
validated, which is the week-1 case; blending in current-season defence once
weeks accumulate is untested.

**Fixed alongside:** `adjusted_projection` had no floor, so a player projected
far below his line came out at minus two receiving yards — not a quantity that
exists, and it fed a correspondingly overstated under.

## Week 1, first two games — projections against actuals

Wednesday and Thursday, four teams, 44 players matched. Small, but the shape is
already legible and it is not uniform.

| market | pos | n | MAE | bias | corr |
|---|---|---|---|---|---|
| receiving yards | WR | 18 | 18.0 | +5.6 | 0.750 |
| receiving yards | **TE** | 10 | **24.6** | **+22.5** | **0.300** |
| receiving yards | RB | 10 | 6.5 | +0.5 | 0.809 |
| rushing yards | RB | 10 | 19.1 | +2.1 | 0.552 |
| rushing yards | QB | 6 | 11.0 | -6.1 | 0.863 |
| receptions | WR | 18 | 1.5 | +0.2 | 0.709 |
| receptions | RB | 8 | 0.9 | -0.6 | 0.848 |
| passing yards | QB | 6 | 90.2 | +52.5 | 0.380 |

*(Superseded Dec 2026: over 500 tight-end games the bias is -1.0. See "The
tight-end bias was ten players" at the end.)*

Running backs and wide receivers are in decent shape. **Tight end receiving is
the worst position on the board** and it is not close: +22.5 yards of bias
against a 0.300 correlation.

**That is uncomfortable, because TE receiving is the one market the matchup
factor was added to.** Finding 9 measured that factor against a *trailing
average* baseline, not against this production model, and a multiplicative
factor above 1.0 applied to a projection already running +22.5 high compounds
the error rather than correcting it. George Kittle carried x1.114 and came in
at 12 yards against a 60.6 projection. Treat the TE factor as unproven in
production until several weeks have settled; if the bias holds it wants fixing
at the projection level, not covering with a multiplier.

Passing yards at +52.5 bias is a second vindication of keeping that market off
the card.

**Our own five picks went 2-3**, which says nothing at n=5. What does say
something is that **all five projections were high** — MAE and bias both
exactly 25.0, so not one under-shot.

---

## The settlement bug that nearly erased week 1

The daily job ran on the Friday, saw that nflverse had published week 1, and
voided **40 of 45 picks** — Tuten, Lamar Jackson, Derrick Henry, CeeDee Lamb,
every one of whom played on the Sunday.

nflverse publishes a week **incrementally**: the Wednesday and Thursday games
land days before the Sunday slate. Settlement assumed that if a week's file
exists then every player in that week is in it, so "no row for this player" was
read as "did not play" when it meant "has not kicked off". The void branch
itself is correct and stays — an inactive player really is a void — it was the
precondition that was missing.

`_load_actuals` now also returns the set of teams present in the file, which is
a different question from which players are, and a pick whose team is absent is
left pending. The card is only scored once no leg is still waiting, since a
parlay cannot be graded off whichever legs happen to have finished. Verified
live: `waiting_on_kickoff: 42`, zero voids.

The 40 rows were repaired back to pending. Nothing was lost — they keep their
line, price and projection — but it is worth recording how close the week came
to being unrecoverable, because a voided pick is indistinguishable from a
legitimate one after the fact.

**A second, smaller one found the same afternoon.** Settlement was aborting
outright with `normalize() argument 2 must be str, not float`: nflverse ships
NaN for a missing `player_display_name`, and a float NaN is *truthy*, so
`if not name` sailed past it. One malformed row took a whole week's settlement
with it. The guard is an explicit `isinstance` now.

## Finding 10 — the receptions market was dead and nobody could see it

Added a per-week snapshot of the whole board (`nfl_board_snapshots`, one row
per market) because the over/under tilt cannot be diagnosed from the picks
alone: you cannot tell from a pick list whether the residuals were already
skewed before the threshold or whether the threshold made them so.

It paid for itself on the first run. **Receptions had fired zero times on 138
rows.**

A threshold only means something relative to how far the residuals actually
spread. Measured on the live week-1 board:

| market | residual spread (p90-p10) | threshold | ratio | fires |
|---|---|---|---|---|
| receiving yards | 22.6 | 10.0 | 0.44 | 34/141 |
| rushing yards | 34.7 | 10.0 | 0.29 | 23/69 |
| receptions | **1.8** | **2.0** | **1.11** | **0/138** |

Receptions was being asked to clear more than its entire spread. Even on the
*raw* projection-minus-line gap, before any rescaling, 2.0 fires 6 times in 138
— so the stated number was always near-prohibitive and the market rescaling
finished it off.

This is the failure mode a pick list cannot show you: a board that produces no
receptions picks looks exactly like a board with no receptions edges.

**Set to 0.75**, between the two yardage ratios, firing at a rate comparable to
rushing yards. A deliberate departure from the stated rule rather than an
oversight, and it changes what gets bet, so it is first on the list to revisit
against settled results.

Effect: suggestions went from 34 to 61, with receptions supplying 27 of them —
and the board's over/under split moved from 24/14 to 28/33. Some of the tilt
was one market being missing, not a bias in the residuals.

**Also captured, for the same reason.** `matchup_factor` now rides in each
pick's `metrics`. Without it there would be no way to ask later whether the
matchup adjustment helped, or to back out what a projection would have been
without one — and a field added after the fact only covers weeks that have not
happened yet.

## Finding 11 — the most stable defensive trait is also nearly inert

Prompted by a fair objection: anchoring team scoring to the Vegas total, which
the upstream notes recommend, concedes the level to the market and leaves edge
only in how a team's production is divided. If the point is to beat the line, the
model wants to be independent of it.

Worth stating plainly that **the shipped pipeline already anchors to the market
twice** — `calibrate_to_market` rescales our projection onto the line's scale and
keeps only the residual, and `probability_offset` centres our probabilities on
the market's. The defence is that both correct a known bias in *our* model (it
shrinks toward the mean, a line does not) rather than importing the market's
opinion of a game. That is a real distinction but a thinner one than it sounds.

**The granular idea does not work.** Split-half stability of a defence's trait,
186,137 plays with participation data, 2022-25 — same method as the prior null
result so the numbers are comparable:

| trait | split-half r | plays per cell |
|---|---|---|
| team: **success rate allowed** | **0.618** | 721 |
| team: EPA allowed per play | 0.397 | — |
| team: EPA per rush / per pass | 0.234 / 0.233 | — |
| team x **personnel**: EPA | **-0.062** | 21 |
| team x personnel: success rate | 0.026 | 21 |
| team x formation: success rate | 0.033 | 95 |
| team x man/zone: EPA | 0.139 | — |

Slicing by personnel or formation does not refine the signal, it destroys it —
one cut is negative. The last column is the mechanism: a team-half-personnel
cell holds about **21 plays**, and a defence's true rate against 12 personnel
cannot be measured from 21 snaps. Formation-vs-formation matchup is not
reachable with the data available, and no amount of modelling fixes a sample
size.

**But team success rate allowed is a genuine find** — r 0.618, more than double
anything in the prior work, well above EPA's 0.397, and computed entirely from
play-by-play. The prior work concluded "defence is weak" from *fantasy points
allowed*, which is volume-contaminated and noisy; success rate is bounded per
play, so explosive plays cannot drag it, and it behaves completely differently.

**And then stability turned out not to be predictive power.** As a player-level
multiplier over four week-1 samples:

| market | MAE change | seasons won |
|---|---|---|
| TE receiving | **-0.24** | **4/4** |
| WR receiving | -0.03 | 3/4 |
| RB rushing | +0.03 | 2/4 |
| RB receiving | +0.02 | 1/4 |
| QB passing | -0.98 | 2/4 |

The whole factor spans 0.94 to 1.06. A six per cent nudge cannot move a
projection far however well it is measured. This is the prior work's warning
arriving from the other direction: there the matchup signal was real but
unstable, here it is real *and* stable and still tiny.

*(Removed Dec 2026: no gain over 2026 weeks 1-16. See "The tight-end bias
was ten players" at the end.)*

**Shipped for tight-end receiving only**, which is the one market clearing the
three-of-four bar. It earns that place by being independent rather than large:
stacked on the existing matchup factor it takes TE receiving from 16.71 to 16.52
MAE, 4/4 seasons, and the two factors correlate **0.110** — different
information, not the same signal twice. Clamped to 0.90-1.12, tighter than the
main factor because the measured spread is tighter. Both are recorded separately
per pick so neither can hide behind the other.

Live board: 34 rows, factors 0.900 to 1.087.

## Finding 12 — the gate, and the one thing that got through it

Every usage result had been scored against a trailing average. The shipped
model is not one — it has an ML layer, a form blend, a depth-role multiplier and
a team budget — so "beats trailing" was a proxy, and a weak baseline flatters
any method. `evaluate.backtest` was run for real: trained on seasons before
2025, weeks 1-8, component projections, identical player-weeks.

**Single seed first, all four markets:**

| market | n | prod | trail | usage | usage-prod | wks won |
|---|---|---|---|---|---|---|
| RB rushing | 524 | **22.21** | 25.17 | 24.01 | **+1.80** | 4/8 |
| WR receiving | 888 | **22.59** | 25.20 | 24.09 | **+1.50** | 2/8 |
| TE receiving | 457 | 15.93 | 16.15 | **15.34** | -0.59 | 5/8 |
| RB receiving | 545 | 11.33 | 12.12 | 11.50 | +0.16 | 5/8 |

The earlier 4/4 and 4/5 wins were beating a weak baseline. Production beats
trailing everywhere by 2.5-3 MAE and beats usage by 1.5-1.8 on the two big
markets.

**Five seeds plus a bootstrap on the difference**, for the two the single-seed
run left open. A 0.15 margin against a +/-0.05 seed lottery cannot be settled by
a point estimate:

| market | n | prod | usage | blend | usage-prod 95% CI | blend-prod 95% CI |
|---|---|---|---|---|---|---|
| TE receiving | 456 | 16.11 | 15.38 | 15.49 | [-1.48, **-0.00**] | [-1.00, **-0.24**] |
| RB receiving | 531 | 11.52 | 11.80 | 11.44 | [-0.33, +0.86] | [-0.39, +0.21] |

**The interval earned its place.** Raw usage scores better than the blend on TE
(15.38 against 15.49) and its interval runs to -0.00 — touching zero — while the
blend's stops at -0.24. A better point estimate with an interval containing zero
is not a better result, so the blend ships and the raw projection does not.
Running-back receiving is a null on both and stays out.

*(Removed Dec 2026: no gain over 2026 weeks 1-16. See "The tight-end bias
was ten players" at the end.)*

**Shipped** as `nfl/usage.py`: tight-end receiving only, an even 50/50 blend,
weight untuned because a weight fitted on the same eight weeks that measured the
effect would be fitting noise. Applied before the matchup factors, since the
blend was measured against the model's own component projection. Live board: 33
rows, usage drawn from 2025 until the current season has two weeks. About four
per cent error reduction on one market — small, measured, and the only member of
this family that survived contact with the real model.

**Three bugs on the way in, and the third is the lesson.** The blend did not
reach the projection-vs-line fit, which would have put the fit and the rows on
different scales; a test caught that. Then the board died twice at runtime with
`NameError` — once a missing import, once a missing local — while all 250 tests
stayed green, because every wiring test inspected source *text* rather than
running the function. There is now a smoke test that actually executes
`build_board` against stubs. Source inspection proves a string is present; only
execution proves the code runs.

---

## Finding 13 — six weeks of settled picks: the availability layer is worth about six points, and the record has three holes in it

First read of the real track record, 2026 weeks 1-6, 513 recorded picks of which
417 have settled (216-195-6, **52.6%**, ROI **-2.9%**). Break-even at -110 is
52.38%, so as a whole the board is paying for itself and nothing more. The
interesting part is not the total, it is what the splits say.

**The availability layer went live in week 4, and the record splits almost
exactly on it.** Weeks 1-3 carry no `avail` and no `depth_rank` on a single
frozen pick; weeks 4-6 carry both on every one. That makes the `by_availability`
split in `/nfl/track-record` an accidental before/after of `nfl/availability.py`:

| | picks | W-L | hit | ROI |
|---|---|---|---|---|
| weeks 1-3, no injury/role view (`avail` null) | 268 | 125-124 | 50.2% | **-7.2%** |
| weeks 4-6, injury/role view live (`avail` ACTIVE) | 245 | 91-71 | **56.2%** | **+3.7%** |

Six points of hit rate and eleven of ROI, on 162 settled bets after the change —
and, per hole 1 below, earned on the roster-designation half of the module
alone, because the practice report has never reached it. Not a controlled
comparison — the weeks differ in every other way too, and week
3 (36-54, -25.0%) is doing a lot of the damage on the early side — but it is the
first evidence that refusing bets on men who are not playing, and on UNDERs
whose role just grew, is worth what it cost to build.

**The vacated-share direction holds up.** `VACATED_SHARE_BLOCKS_UNDER = 0.33`
was shipped as a judgement with nothing settled behind it. The rows that survive
the guard — a vacancy visible but not large enough to block, or an OVER on the
man inheriting it — are the best bucket on the board:

| vacated_share | picks | W-L | hit | ROI |
|---|---|---|---|---|
| major (>=0.33) | 5 | 3-0 | 100.0% | +74.5% |
| minor (0.08-0.33) | 50 | 20-12 | 62.5% | +18.0% |
| none | 458 | 193-183 | 51.3% | -5.3% |

Five picks is not a result and fifty barely is, but the sign is the one the
module predicted: where we can *see* the role change, we are better than the
market, and where we cannot, we are the market.

**The role-conflict verdict predicts, and the losing side of it is still being
bet.** `flag_role_conflicts` adjudicates a conflict against the depth chart and
records `role_conflict_verdict` — `"model"` when the chart agrees with our
projection, `"market"` when it says the market is describing the player's
current role and we are describing an old one. That was shipped recorded but not
acted on, with the explicit note that whether it predicts anything was a
question for the record. It is answered:

| verdict | picks | W-L | hit | ROI |
|---|---|---|---|---|
| model | 48 | 24-12 | 66.7% | **+22.1%** |
| market | 27 | 6-11 | 35.3% | **-35.9%** |
| no conflict | 130 | 65-56 | 53.7% | -1.5% |

Seventeen settled picks is a thin basis for a filter, so this is logged rather
than shipped. But it is the sign the module argued for, and it is the only
bucket on the board that loses more than a third of its stake.

**Rushing yards is the losing market, by a distance.**

| market | picks | W-L | hit | ROI |
|---|---|---|---|---|
| receiving yards | 169 | 79-60 | 56.8% | +6.9% |
| receptions | 207 | 89-76 | 53.9% | -2.9% |
| rushing yards | 137 | 48-59 | **44.9%** | **-15.6%** |

Which is consistent with everything in Finding 8: a backfield split is the role
the projection is worst at, and 137 picks is enough to take seriously. UNDER
(54.8%, +0.8%) also continues to beat OVER (50.2%, -6.6%).

Dropping the two losing buckets, on the 301 settled picks the pick endpoint
returns (week 1 falls outside its 400-row window):

| | W-L | hit | ROI |
|---|---|---|---|
| as it stands | 160-141 | 53.2% | -1.7% |
| drop verdict == market | 154-130 | 54.2% | +0.3% |
| drop rushing yards | 126-97 | 56.5% | +4.0% |
| drop both | 120-88 | 57.7% | +6.3% |
| drop both, weeks 4-6 only | 67-37 | **64.4%** | **+18.4%** |

These are filters chosen after seeing the outcomes, so the last row is an
upper bound on what they are worth, not an estimate of it. Recorded here to be
re-measured on weeks 7+ before anything is cut.

### Four holes the record exposed, and the first one is the big one

**1. The official injury report has never once reached the board.** `_verdict`
does `(report_status or "").strip().lower()`, and nflverse writes a *null*
`report_status` for every player who appears on the report with practice
information but no game designation — 195 of week 6's 376 rows, and a majority
of every week's. `float('nan')` is truthy, so `or ""` does not catch it and
`nan.strip()` raises `AttributeError`. That propagates out of `_fetch`, and
`week_board` answers an exception by returning **the last board it successfully
built**:

```python
except Exception as e:
    logger.warning(...)
    return cached if _cache["key"] == key and cached else Board(...)
```

A board only builds successfully while `inj[inj.week == week]` is *empty* — that
is, before the week's first club files. From the first filing onward every
rebuild raises and silently re-serves the pre-report snapshot. The live week-6
board, rebuilt on demand on 2026-10-19, still reports
`injury_report_rows: 0` and `depth_as_of: 2026-10-13T14:58:07Z`, while the feeds
themselves are current (376 injury rows for week 6; newest depth snapshot
`2026-10-19T14:35:37Z`). Null `report_status` rows exist in all six weeks
(121/182 in week 1), so this has been true since the module shipped.

What survived is the roster-designation leg — `RES`/`IR`/`PUP`/`SUS`/`NON` and
the `I01` inactive flag — because those come from the roster feed, which is read
before the crash. So the layer has been running on *half* its evidence: it knows
who is on injured reserve and who was ruled inactive, and it has never known
who was listed Out or Doubtful on the practice report. **The +6 points above
were earned without the injury report.** The fix is one line — coerce with
`pandas.isna` or `str(x or "")` rather than relying on `or`, in `_verdict` for
both `report_status` and `practice_status` — and the honest consequence is that
the availability measurement above has to be re-taken afterwards, because the
feed it is named for was not in it.

Worth separating from the upstream projection: NFL-API's own
`parse_nflverse_injuries` coerces with `str(... or "").strip().upper()` and
handles the same nulls correctly, so the *projection* has been reading the
report all along. Only the board's gate has not.

**2. Every Monday-night game is stranded, permanently.**

36 picks across weeks
2-5 are still pending, and all 36 are from exactly four games: NYG@LAR (wk2, 7),
PHI@CHI (wk3, 8), ATL@NO (wk4, 14), BUF@LAR (wk5, 7). Every one is the week's
Monday nighter. The cause is in `/nfl/settle` with no arguments:
`target = max((p["season"], p["week"]) for p in pending)` settles only the
single highest week that has anything pending. The settle cronjob refreshes the
board before settling, which *creates* the next week's picks — so by the time
Tuesday's settle runs, the max pending week has already advanced past the week
whose Monday game just finished, and it never goes back. `settle_week` itself is
correct; it waits on each pick's own team appearing in the published file. The
no-arg week picker is the bug. It should iterate every week with pending picks,
not take the max. Until it does, the record is missing one full slate a week,
9% of recorded picks, and it is a biased slice rather than a random one.

**3. About 15% of picks each week are frozen off the August projection.**
NFL-API publishes only the upcoming week to `player_projections`; later weeks
keep their preseason vintage until their own turn comes. `current_week` rolls to
week N+1 as soon as week N's last game is in the past — Monday night — while the
in-season projection for week N+1 is not published until the Tuesday 21:00
Denver run. The board therefore spends roughly a day each week pricing against
an August number computed with `use_injuries=False` and no current-season form.
`projections._is_preseason` catches it and `calibrate_to_market` rescales it, so
it is not blind, but it is a different model:

| frozen | W-L | hit |
|---|---|---|
| before that week's in-season projection | 22-21 | 51.2% |
| after it | 138-120 | 53.5% |

43 settled picks against 258 — directionally worse, nowhere near significant,
and worth re-reading at the end of the season. The cheap mitigation is to not
freeze picks against a projection `_is_preseason` has already flagged, once the
season is underway.

**4. The upstream projection has not been recomputed since week 6.** The
`nfl-api-projections` cronjob has failed every run since 2026-10-15 with
`pyarrow requires NumPy 2.0 or newer, found 1.26.4` — the same pyarrow/numpy
break that took out the roster sync. NFL-API pinned `pyarrow>=7.0.0,<18` in its
own image, but this job pip-installs `nfl_projections` from the `main` tarball
on top of that image and `nfl-data-py`'s `pyproject.toml` leaves `pyarrow`
uncapped, so the cap is only as good as whatever pip decides to leave alone. The
injury and fill-in machinery the board depends on — zeroing OUT and DOUBTFUL
from the nflverse report, promoting whoever is behind them via
`roles.effective_rank`, capping the group with `roles.apply_team_budget` — all
of it runs inside that job, so no run means no fresh view of either. Week 6's
projection carried 105 `injured_out` rows; week 7's, as it stands, is the August
one and carries none.

### What shipped

Holes 1, 2 and 4 are fixed. Hole 3 is left as it is, deliberately.

**1 — `availability._text`.** One coercion helper, applied where the injury
feed is read rather than at each use, so a parquet null never reaches
`_verdict`, a `Player`, or the JSON the screen serialises. Verified against the
live feeds on 2026-10-19: `injury_report_rows` 0 → **376**, `depth_as_of`
`2026-10-13` → `2026-10-19T14:35:37Z`, and the week-6 board went from 455 OUT
and *no* QUESTIONABLE to 503 OUT and 82 QUESTIONABLE — about fifty absences
that had never reached the gate, plus a whole status that had never appeared on
the board at all.

`week_board` also stopped re-serving a stale board silently. The fallback is
still right — the alternative is dropping every availability guard over one bad
fetch — but the copy it returns now carries `stale_seconds` and the reason, and
`summary()` reports both, so the next time this happens the board says so
instead of looking built.

Tests: `_verdict` over every null parquet hands us, and — the ones that would
actually have caught it — `_fetch` and `week_board` executed against stubbed
feeds. Every availability test before this called `_verdict` directly, which is
precisely why a bug in how `_fetch` assembles its arguments survived six weeks.

**2 — the settle walk.** `/nfl/settle` with no arguments now iterates every
week holding an unresolved pick, oldest first, each in its own try so one bad
week cannot strand the others, and reports per-week results plus totals. A
named `(season, week)` behaves exactly as before. The cronjob's curl timeout
went to 600s for the one-time catch-up of weeks 2-6.

**4 — the pyarrow cap**, in `nfl-data-py`'s `pyproject.toml` *and*
`requirements.txt`: `pyarrow>=7.0.0,<18`. The cronjob installs the package from
the `main` tarball over the API image, so the image's own pin could not survive
a resolve it did not control — pip saw 26.0.0 as newest and took it. Under the
cap it resolves 17.0.0, which is the version already in the image and the one
the last successful run used. Guarded by two tests: a parquet round-trip that
exercises the pyarrow/numpy bridge rather than reading a version number, and a
check that the cap is present in both files.

**3 — left alone.** Not freezing picks against a projection `_is_preseason`
has already flagged would be acting on 43 settled bets at a 2.3-point
difference, which is noise, and it would cut 15% of the sample that is meant to
measure it. The two real options are owner calls rather than bug fixes: publish
the upcoming *two* weeks from NFL-API, or roll the board to week N+1 on the
Tuesday publish instead of the moment week N's last game ends. Re-read at the
end of the season.

---

## The lock — open wide, tighten, commit

Shipped on the owner's design: look at the opening line, refine the set as the
week fills in, and commit each bet before its own game. It replaces a freeze
model where a pick was upserted with the current line for as long as it stayed
unresolved, which meant the recorded "bet" was whatever the board last saw
rather than anything anyone could have placed.

**The deadline is each game's own kickoff less two hours, not a time of day.**
The brief was "Thursday night locking at noon Thursday, Sunday bets locking at
11 on Sunday". Anchored per game that comes out at 11:00 Eastern for a 1pm
kickoff — the same answer — and stays right everywhere a flat rule breaks:

| slate | kickoff | lock |
|---|---|---|
| Thursday night | Thu 20:15 ET | Thu 18:15 ET |
| London | **Sun 09:30 ET** | **Sun 07:30 ET** |
| Sunday early | Sun 13:00 ET | Sun 11:00 ET |
| Sunday late | Sun 16:25 ET | Sun 14:25 ET |
| Sunday night | Sun 20:20 ET | Sun 18:20 ET |
| Monday night | Mon 20:15 ET | Mon 18:15 ET |

A flat "Sunday 11:00" locks the late slate five hours early, both night games
nearly a day early, and a London game **ninety minutes after it kicked off**.
There is a London game most weeks in September and October, so that is not a
corner case — it is a silent recording of bets on games already in progress,
which is the exact class of bug `purge_late_picks` exists to clean up after.
Two hours because the official inactives land at ninety minutes; locking after
them would record a price the market had already moved off.

**Three states, and the database enforces the boundaries.** `lock_at` is
stored on the row, so a bet is committed by the clock passing a value already
written rather than by a job running — there is nothing to miss and nothing to
race. The upsert carries `AND (lock_at IS NULL OR lock_at > NOW())`, and the
`open_*` columns are absent from every `DO UPDATE` clause, so neither the
opening number nor a committed bet can be rewritten by a later board. That is
a guarantee from the schema rather than from discipline upstream.

An unreadable kickoff leaves the row open rather than locking it, the same
direction `kickoff_passed` already defaulted: freezing a row we cannot date
would pick a moment at random and call it a commitment.

**Tightening had to be built, not just named.** `freeze_week` was add-only, so
a row recorded on Tuesday that developed a role conflict or an injury flag by
Friday stayed on the record and settled anyway. `_tighten` now drops a
candidate the board has turned down — but only on positive evidence: the market
is on the board *and* the gate declined it. A locked pick, a graded pick, and a
pick whose market is simply not posted are all left alone, because FanDuel
pulls markets routinely and a thin fetch must never read as "the gate declined
these". One bad board refresh would otherwise delete the week.

**What it unlocks.** Both numbers are graded, so the record can now answer a
question it previously could not ask, because the opening line was destroyed by
the next refresh: *would we have been better off firing at open?* The
comparison also yields `moved_to_us` — of the picks whose line moved between
open and lock, the share that moved toward the side taken at open. That is
closing line value measured against our own commitment point, and it is the
best read available on whether a bet was good that does not depend on whether
it won. Nothing to report yet: no pick carries both lines, and the first
numbers arrive when the first locked week settles.

**Read that comparison with hole 3 above in mind, because the lock half-fixes
it and the open half-inherits it.** The board rolls to week N+1 the moment week
N's last game ends, which is Monday night, while the in-season projection for
week N+1 is not published until Tuesday 21:00 Denver. A lock two hours before
kickoff is therefore always on the current projection — the committed bet is
clean, which is the structural fix hole 3 was asking for. The *opening* line,
though, is captured on whatever board first carried the market, and for a
Monday-or-Tuesday open that can still be the August vintage with
`use_injuries=False` behind it. So if the open grades worse than the lock, part
of the gap may be the projection rather than the price, and the two cannot be
separated from the record alone. Splitting the comparison on whether the open
was taken against a `_is_preseason` board is the way to tell, and is worth
adding once there are enough locked weeks for it to say anything.

One consequence worth stating plainly. Every settled pick is necessarily a
locked pick, since the lock precedes kickoff which precedes settlement — so the
track record remains a record of committed bets, and dropping an unlocked
candidate removes something that was never one.

---

## Finding 14 — seven weeks: the model is loud, rushing is a sink, and the card picked the worst legs

Weeks 1-7, every pick in `nfl_picks` (546, 533 settled): **271-262, 50.8%,
-5.7% ROI**. The parlay card is **0 for 6**. That is down from 52.6% / -2.9% at
Finding 13, because the 75 picks settled since — the stranded Monday games plus
week 7 — went **32-43 (42.7%, -18.3%)**. Those 75 are the out-of-sample test of
everything Finding 13 proposed, which is what makes them worth more than their
count.

### Where it misses

**The model is three times too sure of itself.** Its picks average a 60.2%
`model_p`; they win 50.8%, under the 53.9% the price implied. Above 75% the
model went 8-13. Hit rate does not rise with the edge — it falls:

| edge | picks | hit | ROI |
|---|---|---|---|
| 0-5 | 114 | 50.0% | -6.8% |
| 5-10 | 241 | **54.4%** | -0.3% |
| 10-15 | 103 | 48.5% | -8.3% |
| 15-20 | 38 | 42.1% | -21.0% |
| 20+ | 37 | 45.9% | -13.6% |

The largest disagreements are the stale-role cases of Finding 8, not the best
bets.

**Rushing yards is where most of the money went**: 60-81, 42.6%, -19.9%. The
projection lands further from the result than the line does on two rushing
picks in three (MAE 31.0 against the line's 24.0), and its gap to the line
averages 18 yards in the direction it bets. Lines of 60-80, the feature backs,
went 20-40. It lost in both halves: 53-67 on the picks Finding 13 saw, 7-14 on
the ones settled after.

**The "market" verdict kept losing out of sample**: 7-15 before, 3-6 after,
10-21 overall (-41%). Finding 13 recorded it and did not act on it, and it cost
roughly nine units in the meantime.

**The card took the worst legs on the board.** It ranked by edge, so it took
the loudest disagreements: 11 of 14 legs were rushing yards, the market the
model reads worst. Replayed on the settled weeks under
today's gate, edge order sweeps 1 of 7; ordering by `calibrated_p` sweeps 4 of 7.

**What still works**, with rushing and the market verdict removed (364 picks,
201-163, 55.2%, +2.1%): receiving-yards edges of 0-8 points went 48-24
(+25.4%); depth-chart rank 1-3 went 97-57; rows with a visible vacancy went
28-15 (+23.4%). Depth rank 4+ went 3-9 — too thin to act on, but worth watching.

### Plays we did not take

There is no answer for props, and that is a finding in itself: only the picks
and a per-market summary were ever stored, never the full board, so a prop we
passed on cannot be graded after the fact. Touchdowns can be answered, because
the projection's TD inputs are kept upstream: replaying the TD model over every
projected player in weeks 1-7, players it gave 40%+ scored 47 times in 85 (55%), while the
TD page showed only a relative edge and no EV, so none of them was ever a
recommendation. Now that TD picks are recorded with their
prices, from week 8 onward they can be graded.

### Touchdowns: the model was good and nobody was using it

`td_probability` checked against 2026 weeks 1-7 (2,318 player-games that
played): **AUC 0.721**, Brier 0.135, and calibrated to within a couple of points
except at the top, where it runs cold (reads 44%, scores 52%; reads 54%, scores
73%). A two-parameter logit recalibration (`TD_CAL_INTERCEPT 0.287`,
`TD_CAL_SLOPE 1.085`), with each week held out in turn, puts every bucket with
depth within a point. That held-out calibration is what licenses the change of
stance in `price_td`: the calibrated probability is compared with the *raw*
price, vig included, so it has to beat the margin on its own and no devig
assumption can create an edge. A TD pick needs `p_cal >= 0.20` and an edge of
5+ points, and records into `nfl_picks` as `anytime_td` OVER 0.5, settling on
rushing + receiving + return TDs. Both thresholds are judgements: no TD price
was ever stored before, so profitability against FanDuel's price is unmeasured.

### Games: what a simulation can and cannot claim

The 90 settled game predictions — which nothing had ever settled, since the
cronjob never called `/nfl/games/settle` — went 43-42 ATS against the close and
40-50 on totals. Over 2016-25, refit weekly, the points model goes 48.8% ATS on
2,572 games and worse as its disagreement grows. An EPA-per-play rating built
for this purpose adds nothing once the closing spread is known (fitted 2016-20,
tested 2021-25: the spread's coefficient is 1.08, MAE unchanged at 9.83). **Our
own number is not a spread bet**, and the Games tab says so: its spread and
total views are labelled leans, recorded and graded, never recommended.

What survives is market-internal. Simulate the game from the book's own spread
(20,000 runs, each drawing a real game's margin and total miss jointly, so key
numbers survive) and compare the win probability with the moneyline's
vig-inclusive price. Fitted on 2010-18, tested on 2019-25:

| ML longer than spread implies by | bets | ROI |
|---|---|---|
| 2+ pts | 330 | **+8.5%** |
| 3+ pts | 106 | +21.2% |

It is almost entirely underdogs (+13.5% on 258; favourites -9.6% on 72), it
swings by season (-23% in 2022, +63% in 2023), and a bootstrap puts an 18%
chance on its true ROI being zero or worse. These are closing consensus lines,
not FanDuel's — the mechanism carries over, but the size is untested. It ships
as the one game recommendation, with its live record printed next to it.

Also found: the game model had **never attached to a game on the board**.
Predictions were keyed `DAL @ PHI` and FanDuel events `Dallas Cowboys @
Philadelphia Eagles`; `names.event_teams` joins them.

### What shipped

* `model.BETTABLE` drops rushing yards (still priced and shown).
* `card._qualified` refuses `role_conflict_verdict == "market"` and any edge
  above `MAX_EDGE_PTS = 12`. The cap is the least proven of these: invisible
  in-sample (35-29 above it), 4-12 out of sample, 39-41 overall.
* The card ranks by `calibrated_p` — the fair price plus `CALIBRATION_KEEP =
  0.15` of the model's log-odds disagreement (likelihood optimum 0.10-0.20 on the
  364 gated picks). Selection thresholds are unchanged on purpose: re-cutting
  them on this scale would be a second rule fitted to the same picks.
* Touchdown picks, recorded and settled; `track_record` reports them in their
  own `touchdowns` block so the prop splits stay comparable over time.
* `nfl/gamesim.py`; the game record grades the moneyline picks and the leans at
  the FanDuel prices recorded with them (`nfl_game_predictions.sim`); the settle
  cronjob now settles games.

Replayed on weeks 1-7, today's prop gate keeps 284 of 533 picks at 162-122,
57.0%, +4.7%. **Read that as an upper bound**: the rushing and verdict cuts were
confirmed out of sample, but the cap was found by looking. Weeks 8+ are the
real test, and the first thing to check is whether the over-cap rows stay bad.

---

## Operations

**Daily settlement** runs in-cluster at 13:00 UTC
(`helm/sharp-edge/templates/nfl-settle-cronjob.yaml`). It refreshes the board
first — which is what *records* the upcoming week, since the freeze happens on
the read path — then settles whatever is pending. Daily rather than weekly
because nflverse's publish time is not guaranteed, a Monday-night game lands a
day after the Sunday slate, and both calls are idempotent.

**Daily report** at 14:00 UTC, an hour after settlement: a scheduled cloud agent
reads `/nfl/track-record` and `/nfl/screen` and writes a short check-in. Its
most useful section is the third one — `held_prior_only` non-empty with an
established name in it means the projections table upstream has gone stale or
started mis-joining names again, which is exactly how the Cook/Etienne bug would
resurface.

**Recomputing projections after an upstream fix.** The projections cronjob
pip-installs `nfl_projections` from the tarball of `Gin-G/nfl-data-py@main`, so
a fix merged there needs no image rebuild — only a re-run:

```bash
kubectl create job -n nfl-api --from=cronjob/nfl-api-projections proj-manual
```

It takes ~35 minutes (a 5-seed ensemble). Afterwards the board must be rebuilt
with `?force=true`, because the screen caches the projections it fetched for ten
minutes and would otherwise serve the pre-fix numbers.

## The role lotto (2026-11-03)

**Question.** Week 8's lotto drew backups (TeSlaa 26 snaps, Sample 29, Boerkircher, Meyers) at 5+ yard rungs on a 3-of-4 streak. Does a player's opportunity — snap floor, target share, target volume and steadiness — predict a rung cashing beyond the streak and the cushion?

**Data.** Every 2024-26 WR/TE/RB player-week with five prior games for the same team, at FanDuel's rung spacing (receptions 2-6, receiving yards 10-80): 136k rung-weeks, 31.6k with 3+ of 5 hits. Game logs from snap counts joined to box scores, zeros where he played and recorded nothing. Scripts: `backend/scripts/role_lotto/` (`build_frame.py` → `compare_features.py`, `fit_confidence.py`, `price_check.py`; the last needs `nfl_alt_prices` exported to `prices.csv`).

**Findings.**
- Cushion (median of five / rung) dominates: 5/5 streaks hit 65% at cushion 1.0-1.3, 89% above 2.2.
- Opportunity adds little overall (train 2024, test 2025-26: AUC 0.6925 → 0.6935) but separates the borderline: among legs streak+cushion rate 60-75%, the low-role quarter (41% snap floor, 4.5 targets) hit 59%, the steady-role quarter (72%, 8.1) hit 70%.
- Opponent receiving yards allowed to the position (prior five) adds nothing measurable.
- Confidence logit (trained 2024-25) is calibrated on 2026 holdout: 55/59, 65/66, 75/75, 85/85, 93/93 (said/hit).
- **Against prices** (week 8 archive only, 638 rungs): calibrated overall (62.5 said / 62.7 hit) but the book priced them at 70.6% — flat -12%. Where the model saw a 5+ pt edge: low-role legs hit ~29%, role-floor legs 50% against 52% implied (+1% flat ROI, n=76, 26 players). The book knows who is a backup.

**Shipped.** Lotto legs: snap share ≥50% in each of the last five, target share ≥12%, 4+ of 5 cleared, confidence model ≥3 pts over the rung's fair price, props model not below fair, -300 to +150; chance read halfway (logit) from fair to the confidence model. The old streak lotto stays on paper as `lotto_streak`, the control. Short stack and anchored lotto now draw from the role legs.

**Not established.** That role legs beat the price: one priced week, correlated legs. Judge on `nfl_paper_tickets` leg hit rate vs `p_cal` and implied after 3+ weeks.

## The lotto widens: rushing, touchdowns, alt spreads and totals (2026-11-06)

The owner asked for the lotto to draw on rushing again, on likely touchdowns, and on FanDuel's alternate spreads and totals. What the data said about each, and what shipped:

- **Rushing** (`scripts/role_lotto/rush_frame.py`, `fit_rush.py`, `rush_price_check.py`). Same method as the receiving study, carry share in place of target share. Fitted on 2024-25, held out on 2026 (n=1,942 rungs): said 55 / hit 54, 65 / 61, 75 / 71, 85 / 85; role adds to history (AUC 0.745 → 0.760). Carry share ≥40% calibrates the 55-80% band (said 68.6 / hit 68.7); the snap floor added nothing. **Against week 8's alt rushing prices** (195 rungs, 54 players): role legs at -300..+150 hit 53% vs 61% implied, model-edge legs 48% vs 59%, no-role legs 34%. No edge on the one priced week, and a bad week for every short leg.
  Shipped: rushing rungs join the role lotto on carry share ≥40%, 4+ of 5, the rushing confidence model ≥3 pts over fair. The props model, which is what lost on rushing in Finding 14, is not consulted.
- **Touchdowns.** Only week 8's 15 TD picks are graded, so there is no record to fit. On the week-9 board our TD model sits *below* the book on every short price (Gibbs -400: book 80%, model 69%; McCaffrey -320: 76% vs 55%), the reverse of its longshot edges. Short favourites are where books are sharpest.
  Shipped: anytime TDs whose quote, less an assumed 8% margin (FanDuel posts no "No" side), gives at least 45%, about even money or shorter, priced at that book chance. Our model's number is shown, not used.
- **Alt spreads and totals** (`ALTERNATE_HANDICAP`, `ALTERNATE_TOTAL` on the event's "popular" tab). Every rung is posted on both sides, so each is de-vigged against its own opposite. No model: the game model adds nothing to the closing spread (Finding 14).
  Shipped: at the fair price, a fair chance of 50%+ (about -115 or shorter), at most one game line per game, as a spread and a total from one game move together. The first build without the 50% bar took two plus-money totals at 38% and 42% to fill games with no role leg.

TD and game legs carry no claimed edge, so the knapsack takes one only where nothing likelier pays as much; they are filler for thin slates, not picks. The paper strategy `lotto_receiving` is the role lotto as it was (receiving only), the control. The strategy lab now splits each strategy's legs into receiving, rushing, TD and spread/total, each with hit rate against the chance it was priced at. Judge each kind there after 3+ weeks.

## Finding 15 — the season audit: nothing on the board beats the price yet (2026-11-23)

The owner asked for an audit after a poor season. Weeks 1-10 settled (week 11
mostly pending), read from production with `backend/scripts/season_audit.py`,
which is read-only and re-runnable. The bar throughout is the chance the book's
price implied, not 50%. Picks share games, players and weeks, so every ± below
(binomial, 95%) is narrower than the truth.

**The headline.** 662 settled recommendations hit 48.0% against an implied
51.3% across types, **-48.3 units**. The record since Finding 14's rules
(week 8+) is 45-78, -15.7 units, and touchdowns are most of that.

**Props: the book's price is the better forecast than ours.** 600 settled
props: hit 50.8% ±4.0, price implied 54.0%, our `model_p` 60.1%. Brier, ours
minus the book's: **+0.0110 ±0.0069**, so the raw price forecasts the outcome
better than the model does — the first time that is measured rather than
inferred from ROI. The hit rate does not rise with our probability (0.50-0.55:
47%; 0.60-0.65: 51%; 0.75+: 41%) or with the edge (12+: 49.6%). Finding 14's
"the model is loud" is the same fact; `CALIBRATION_KEEP = 0.15` still keeps a
slice of a disagreement that carries no information. Under the current rules,
61 settled props hit 52.5% ±12.5 against 54.7% implied: not yet better, not
yet distinguishable.

| market, side | n | hit | implied | units |
|---|---|---|---|---|
| receiving yards over | 86 | 57.0% | 53.2% | +6.2 |
| receiving yards under | 109 | 54.1% | 53.1% | +2.0 |
| receptions over | 124 | 48.4% | 54.2% | -13.8 |
| receptions under | 137 | 55.5% | 55.8% | -0.6 |
| rushing yards over | 87 | **39.1%** | 53.2% | **-23.0** |
| rushing yards under | 57 | 47.4% | 53.1% | -6.2 |

Receiving yards is the only market above its price, both sides, and it is the
market Finding 14 already named as what works. It is ±10 points per side, so
it is a candidate, not an edge.

**Touchdowns, shipped at week 8, are the biggest leak since.** 11-40 (21.6%
±11) against 25.0% implied and 34.4% claimed, -10.7 units; +200 to +399 went
3-17 against a claimed 36.6%. Brier ours minus book +0.021 ±0.021. Finding 14's
AUC 0.721 was measured over every player who played; the picks are the
players where the model disagrees with the price, and that subset is where the
book knows something the model does not — the same lesson as the role lotto's
"the book knows who is a backup".

**The role-lotto check scheduled for 3+ weeks: it failed.** 208 distinct
settled legs across all paper strategies, weeks 8-10: hit **42.3% ±6.7**
against 55.6% implied and 56.7% `p_cal`. Every week is below (47, 39, 43%).
Short legs (-200 or shorter) hit 50% against 71% implied; plus-money legs 23%
against 36%. The confidence model's 2026 holdout calibration (said 75, hit 75)
was over every rung; the legs the lotto selects against the price lose
calibration the same way the touchdowns do. Settlement was checked: of 41
losing legs with an actual of exactly 0, 40 had offensive snaps in nflverse
(Henry and Cook 0 catches at -420, Ferguson injured after 4 snaps). The other,
Emanuel Wilson's week 8 TD, had no offensive snap but a snap-count row, so the
void rule stood. The tickets are 4-73 across seven strategies. At 42% legs
against 56% prices each leg returns ~0.76 of its price, so a 10-leg ticket's
expected value is ~6% of its payout: -94%.

**Placed bets: 0-5, -2.3 units**, all parlays (two 2-leg pairs of short
receiving legs at 1u, three 7-10 leg lottos at 0.1u).

**Games** behave as Finding 14 said: margin MAE 9.82 against the market's
9.35, ML picks 1-3, totals leans 17-12 (+3.6, n=29, noise).

**No closing-line value.** Of 96 picks with an open and a lock price, 21 lines
moved and 52.4% of those moved toward us; ROI -8.0% at open, -9.4% at lock.
Our picks do not anticipate where the market goes.

### What it means

Every disagreement-with-the-price product on the board loses to the price,
and the losses grow with the disagreement. The fixes so far have been cuts
(rushing, the market verdict, the edge cap), each found on the record it was
then judged by. Proposed, for the owner to decide, nothing changed yet:

1. Touchdown recommendations and the role-lotto tickets to paper only.
2. Recommendations limited to receiving yards, kept small, with everything
   else recorded on paper so the record keeps growing without units on it.
3. No placed parlays beyond two legs: the per-leg deficit compounds.
4. Any new signal judged by Brier against the raw price, on picks it did not
   select itself, before it is allowed to pick.

## Finding 16 — FanDuel's alt ladders know everything we do; the parlays now buy the cheapest margin (2026-11-23)

**Question** (the owner's, after Finding 15): can the double-up and the lotto
be built from better legs — players with known work at rungs well under
their usual output, "Malachi Fields 15+ when his line is ~30"?

**Data.** The alt-price archive (every rung FanDuel priced, from week 8),
now readable at `GET /nfl/alt-prices`. 16,091 rungs, 14,210 graded in weeks
8-11 against nflverse box scores (void without an offensive snap; a rung
whose game is not yet in the box scores is skipped). Each carries the
player's last five games and role as the live board would have read them
(`altparlay.recent_values`). Scripts: `backend/scripts/rung_study/`
(`build.py` → `compare.py`, `beyond_price.py`, `leg_rules.py`). CIs bootstrap
over player-weeks, since one player's rungs move together.

**Every kind of rung loses.** All rungs: hit 35.6% against 40.9% implied,
-20.5% flat ROI. No slice of market, price, cushion or role is positive.
The margin is ~7-11% from -500 to +199 and **-31% past +200**; receptions
(-28%) are worse than receiving (-17%) or rushing (-19%).

**Nothing we hold predicts a rung beyond its price.** Logistic fit of the
result on logit(implied) plus each candidate, one week held out at a time,
against a price-only refit on the same rows (held-out log-loss, + is worse):
cushion + streak +0.0002 [-0.0007, +0.0012]; role +0.0039 [+0.0010,
+0.0067]; props model +0.0003; line move since open +0.0003; everything
+0.0036 [+0.0010, +0.0064]. The role features *hurt* out of sample, and the
rungs the full fit rated 5+ points over the price hit 20% against 34%.
This is Finding 15's "the book knows who is a backup" generalised: the ladder
already prices role, form and streak.

**What is left is margin.** A parlay to a fixed payout pays the sum of its
legs' margins, so the measure is margin per unit of log payout
(-log(1+ROI)/log(decimal)):

| legs | rungs | ROI | margin per log-payout |
|---|---|---|---|
| old double-up (3/4 streak, props edge 4-12) | 524 | -20.6% | 0.56 |
| steady role, cushion 1.6+, -500..-150, no receptions | 386 | -13.0% | 0.49 |
| old lotto (steady, 4/5, -300..+150) | 463 | -14.6% | 0.34 |
| +100..+199, any | 2,092 | -11.0% | **0.13** |
| +200 and longer | 6,970 | -30.9% | 0.19 |
| -500 and shorter | 1,545 | -7.6% | 0.73 |

A 1000x ticket (log 6.9) keeps e^(-6.9 x margin) of its fair value: ~10% on
the old lotto's legs, ~40% on +100..+199 legs. A 2-3 leg double-up has to use
short legs, where margin per payout is highest; the owner's kind is the least
of those.

### What shipped

* Each double-up and lotto leg is priced at `measured_p`: its implied chance
  times the hit/implied ratio its market and price band returned here, each
  cell shrunk to its band with weight 300 rungs. The knapsack maximises that
  chance, which is the same as minimising margin.
* **Double-up**: `double_up_legs` — over the role floor, median of the last
  five at least 1.6x the rung, receiving or rushing yards, -500..-150, two or
  three legs (`max_legs`), to even money.
* **Lotto**: `lotto_legs` — any rung of a player over the role floor, at the
  measured price, -300..+199, **one leg per game** (FanDuel's same-game
  bundle shading is a margin on top), plus the existing TD and game legs.
* The old builds stay on paper as controls: `double_up_edge`, `lotto_conf`.

Replayed on weeks 8-11 (in-sample: the ratios were measured on these
weeks): the new double-up hit 1 of 4 at +102..+104, claiming 39%; the old
rule hit 1 of 4, claiming 46%. The new lotto's legs went 6 of 28. Four
tickets settle nothing; the leg ROIs above are the evidence.

### Not established

* That any of this is *profitable*. It is the least-losing build of the
  bets the owner wants; every leg kind still loses to the price. The one
  untried route to a real edge is price shopping — `oddsapi/` fetches every
  book's price for a prop, but production has no `ODDS_API_KEY`, so no
  FanDuel price has ever been compared with another book's.
* The double-up's 1.6 cushion and the receptions cut were chosen looking at
  these weeks. Judge from week 12 on, against `double_up_edge`.

**Addendum, same day (owner's calls).** The double-up now takes receptions
(with them -15% a leg against -13%, within noise) and needs the rung cleared
in 4 of the last five (-12%): the owner's "consistency" — the example was a
hand-built ticket (Malachi Fields 15+, Brian Thomas 5+, Reggie Virgil 5+) lost
on Virgil, a depth receiver the new rule would not take: no five-game role. Two legs may share a game (`per_game` 2), as the
owner plays these as same-game parlays and a one-game night has no other way
to build one. `SGP_SHADE` 0.85 → 0.975 from the first real betslip quote:
Chase Brown 40+ rushing (-160) + Treylon Burks 2+ receptions (-245), product
+129, paid +123. One quote.

### 2026-11-23 — Projection-picked double-up and lotto (owner's call), price builds to paper

The owner: "pick legs that our projections have people clearing, and that
difference should be noticeable ... find the break in the odds that maximizes
our return." From week 12 the headline double-up and lotto take a rung only
where our model's chance (`model_p`) is high (70%+ double-up, 55%+ lotto) and
5+ points over the book's fair chance, with the role floor and 4-of-5 / 3-of-5
recent clears (passing: the starter). Anytime TDs qualify where the TD model is
45%+ and over the book's fair. The knapsack maximises our chance read halfway
toward the book (PROJ_KEEP 0.5, logits) -- not ours alone -- because on the
weeks 8-11 archive (14,210 rungs) our chance tracked hit rates within 2-4 pts
overall, but the 112 rungs where we were 60%+ and 8+ pts over the book hit 55%
(ours 74%, book 62%, ROI -10%), and taking each ladder's best rung by our own EV
returned -34% (drifts to longshots). The measured-price builds that led week
11's Monday rebuild stay on paper as `double_up_price` / `lotto_price`; paper
legs now record `p_proj` so the gap can be graded. Prior: expect the price
builds to do better; the record decides.

First run, MNF week 11 (CIN @ WAS), offline: from the alt ladders only Jayden
Daniels' passing rungs qualified; with main-line props, ~8 players did, mostly
QB/RB rushing and low-volume pass catchers (Sinnott, Sample, Van Jefferson) --
the "obscure players" the owner dislikes, which the role floor would drop on a
real board. A one-game night cannot reach 1000x under these rules. Main-line
props are candidates from 2026-11-24 (`board.main_rungs`, projection builds only).

## The tight-end bias was ten players (Dec 2026)

Week 1's +22.5 yards came from n=10. Scored over weeks 1-16 of 2026, every
projection NFL-API still holds, availability discount undone, for players who
have a row in nflverse's weekly stats and were projected for 15+ yards:

| receiving yards | n | projected | actual | bias (s.e.) | median miss | MAE | corr |
|---|---|---|---|---|---|---|---|
| TE | 500 | 35.1 | 36.2 | **-1.0** (1.2) | +2.6 | 20.1 | 0.36 |
| RB | 289 | 23.1 | 23.5 | -0.4 (1.4) | +4.7 | 17.1 | 0.21 |
| WR | 1,217 | 40.4 | 48.1 | **-7.8** (1.0) | -1.3 | 26.8 | 0.45 |

Nothing to fix for tight ends. Wide receivers are the ones projected low, mostly
through big games: the typical miss is close to zero. The board rescales every
market onto FanDuel's lines, so that average doesn't reach the picks directly.

**The adjustments on top of the projection earned nothing this season.** Rebuilt
with the shipped code, usage as of each week. Change in MAE against the plain
projection, positive is worse, bootstrapped over players:

| | n | change in MAE | weeks better |
|---|---|---|---|
| TE yards, usage blend | 500 | +0.13 [-0.22, +0.49] | 8/16 |
| TE yards, blend + matchup + success rate (live) | 500 | +0.35 [-0.34, +1.06] | 6/16 |
| RB receiving yards, matchup (live, 10+ yards) | 502 | +0.06 [-0.22, +0.30] | 6/16 |
| RB receptions, matchup (live, 1.5+) | 485 | **+0.05 [+0.01, +0.09]** | 4/16 |

The matchup factors were validated on week 1 with the prior season's defence, and
the board went on using last season's defence all year. RB receptions is worse by
more than noise. The others can't be told from zero, in a season none of them was
fitted on, so they add complexity without a measured return.

**Removed.** `nfl/matchup.py` and `nfl/usage.py` are gone, and the board prices
the model's own projection. Built both ways on identical lines: week 17 went from
14 suggestions to 16 (all 14 kept, two tight ends added), week 16 from 20 to 19
(17 in common), and the two-leg card was the same both weeks. Week 16's picks
went 10-10 with the adjustments and 9-9 without (one ungraded, no box-score row),
which says nothing at that size.
Picks recorded before the change keep their factors in `metrics`.

## The Monday-to-Tuesday window now uses last week's forecast (Dec 2026)

Hole 3 in Finding 13, closed. The board rolls to week N on Monday night and
NFL-API publishes week N on Tuesday night, so for about a day the board priced
August's numbers. But every NFL-API run also archives a forecast of each later
week, readable with `/projections/?week=N&as_of=N-2`: week N as projected during
week N-1. Weeks 3-16 of 2026, same players scored on all three, players with a
stats row:

| market | n | MAE August | MAE last week's | MAE final | corr August / last week's / final | last week's beats August |
|---|---|---|---|---|---|---|
| receiving yards | 2,400 | 22.92 | **20.50** | 20.24 | 0.45 / 0.56 / 0.57 | -2.41 [-3.23, -1.71], 14/14 weeks |
| receptions | 2,411 | 1.68 | **1.48** | 1.47 | 0.43 / 0.57 / 0.58 | -0.19 [-0.27, -0.12], 14/14 |
| rushing yards | 1,004 | 26.63 | **21.86** | 21.51 | 0.34 / 0.59 / 0.61 | -4.77 [-6.59, -3.07], 13/14 |
| passing yards | 423 | 82.52 | **65.92** | 62.60 | 0.27 / 0.51 / 0.55 | -16.60 [-25.86, -8.53], 12/14 |

`fetch_projections` uses it whenever the live week is still August's, from week 3
on; weeks 1 and 2 have nothing newer. If the archive can't be read, August stands.
Players ruled out the week before carry no numbers in that forecast (about 11 a
week who then played), so they have no row until Tuesday night.

**It mattered most for the two-leg card.** The card freezes at the first build
that can make one, and all 16 cards for weeks 2-17 froze before that week's own
projections were published. The 4-12 record for weeks 1-16 is therefore a record
of August's numbers, not of the in-season model. Cards from week 18 on are the
first that aren't. Paper tickets and TD picks, which are held back on a preseason
projection, now start on Monday night as well.

## Refitting passing yards: calibrated now, still not a bet (Dec 2026)

**Why it ran hot.** Two reasons. The model compared a quarterback's average with
the line as a ratio of logs, and quarterback averages regress toward ~225 in
plain yards. And it was fitted on 2015-22: starters threw for 253 yards a game in
2015 and 227 in 2026. Passing now has its own three-term logistic in yards
(last four games, season to date, the line), fitted on 2020-25 starters (15+
attempts a game). Scored on seasons outside the fit:

| test | form | log loss | reads 70%+ | lands |
|---|---|---|---|---|
| 2023-25, fitted on 2015-22 | log (old) | 0.5413 | 82.7 | 78.6 |
| 2023-25, fitted on 2015-22 starters | yards | 0.5365 | 81.2 | 79.4 |
| 2026, fitted on 2015-22 | log (old) | 0.5329 | 82.7 | 79.3 |
| 2026, fitted on 2020-25 starters | yards (shipped) | **0.5292** | 80.8 | 80.0 |

Adding attempts changed nothing. The 2026 improvement there is -0.0036
[-0.0089, +0.0017] by quarterback game, so on trailing form alone it is not
settled.

**On FanDuel's own ladders.** The app has archived every passing rung since week
8: 2,581 rungs over 266 quarterback games through week 16. Boards rebuilt week by
week with the shipped centring and shrink (the old form reproduces the stored
probabilities at r = 0.997):

| | log loss | reads 70%+ | lands |
|---|---|---|---|
| FanDuel's fair price | **0.4668** | 81.4 | 80.5 |
| old form | 0.4725 | 82.7 | 80.1 |
| new form | 0.4686 | 81.2 | 80.5 |

New beats old by -0.0039 [-0.0078, -0.0001], 6 of 9 weeks. Neither beats the
price.

**Why it stays off the card.** Regressing the result on the market's median and
our disagreement with it gives our projection a weight of **+0.05
[-0.18, +0.27]** (265 games). The market's median missed by 58.5 yards on average,
our projection by 68.1. A second forecast built from form, opponent, Vegas team
total and wind did no better: -0.04 [-0.41, +0.40]. A weight as large as 0.25
can't be ruled out, so look again with a full 2027 of ladders.

**Passing rungs in the parlays (bar raised, see below).** `altparlay.PROJ_MARKETS` lets a
passing rung into the double-up and lotto when our chance is 5+ points over fair.
Every archived rung that met the chance, gap and price rules, before the
starter and one-leg-per-player rules:

| rule | form | rungs (games) | we said | fair | landed | ROI |
|---|---|---|---|---|---|---|
| lotto, 55%+ | old | 86 (49) | 68.1 | 58.2 | 59.3 | -3.2% [-25, +21] |
| lotto, 55%+ | new | 84 (49) | 66.5 | 57.6 | 53.6 | -11.3% [-34, +13] |
| double-up, 70%+ | old | 78 (53) | 80.1 | 70.8 | 74.4 | -0.4% [-15, +14] |
| double-up, 70%+ | new | 50 (36) | 77.5 | 69.5 | 64.0 | -12.0% [-36, +7] |

They land near the price, not near what we said. Nothing here separates the two
forms, and nothing shows the gap is worth paying for.

**The bar for passing legs is now 10 points, not 5** (`PASSING_MIN_GAP`; owner's
call to keep the legs and be stricter). Same archive, new form:

| gap | lotto rungs (games) | landed / fair | ROI | double-up rungs (games) | landed / fair | ROI |
|---|---|---|---|---|---|---|
| 5+ | 84 (49) | 53.6 / 57.6 | -11% | 50 (36) | 64.0 / 69.5 | -12% |
| 8+ | 42 (26) | 45.2 / 55.0 | -21% | 18 (13) | 77.8 / 66.4 | +12% |
| **10+** | 24 (15) | 58.3 / 53.3 | +3% [-39, +42] | 9 (8) | 88.9 / 63.8 | +33% [-5, +55] |
| 12+ | 12 (8) | 75.0 / 51.6 | +38% | 4 (4) | 100 / 60.7 | +55% |

The bar was chosen on the games it is scored on, the lotto gets worse before it
gets better, and the two columns share games, so this is a cautious setting and
not evidence of an edge. It lets through about a quarter as many rungs.

**The lean toward low-line quarterbacks was checked and stays.** The formula pulls
an estimate toward ~225, and the board feeds it one already on the market's
scale, so at the market's own median it reads over for low lines and under for
high ones. That looks like an artefact. Removing it scored worse: log loss 0.4781
against 0.4686. The old form leaned by the same amount, and results leaned that
way too: the lowest third of lines (192 on average) cleared the median 60.7% of
the time, n=89, against 44.3% and 48.9% for the other two. That is one half
season; recheck it before relying on it.

## Offseason role change and coaching: tested on six week 1s, not shipped (2026-12-30)

Finding 8 asked for a projection that knows what a player is *going to* do. Some
of that already exists upstream: NFL-API's August path runs the share model
(depth rank blended with a returner's or mover's own share), at a weight of 0.2
inside each position group and with the group's total held fixed. The question is
whether leaning on it further helps the yards a prop settles on.

**Set-up.** Weeks 1 and 2 of 2021-26. The board is the production network's
components (2 seeds, trained on the prior season and any games already played)
times the depth-rank multiplier. The candidate is predicted share x team volume
(half last season, half league) x the player's own efficiency, regressed. The
blend weight is fitted on the other five seasons; intervals resample team-weeks.
Players who played, projected above a small floor. Change in MAE, negative is
better:

| week 1 | n | board MAE | blend | seasons won | role changed or new team |
|---|---|---|---|---|---|
| RB rushing yds | 398 | 21.59 | -0.86 [-1.65, -0.04] | 4/6 | -0.33 [-1.74, +1.16] |
| RB receiving yds | 373 | 11.92 | -0.38 [-0.78, +0.02] | 5/6 | -0.76 [-1.38, -0.09] |
| WR receiving yds | 673 | 23.80 | -0.12 [-0.51, +0.27] | 2/6 | -0.01 [-0.61, +0.63] |
| TE receiving yds | 313 | 17.23 | -0.56 [-1.27, +0.15] | 5/6 | +0.04 [-1.13, +1.19] |
| WR / TE / RB receptions | 664 / 282 / 366 | 1.61 / 1.42 / 1.35 | -0.01 / -0.05 / -0.02, all spanning zero | | |

By week 2 every overall interval spans zero. Of the week-1 rows only rushing
yards clears it, barely, as one of seven looks, in a market the board doesn't
suggest from, and the gain isn't on the men whose role changed. **Promoted backs are
still projected low** (-9.5 rushing yards, n=50), but the share version is lower
still (-11.4), so it is no cure for the case that started this.

**Coaching, by its ceiling.** Rather than guess a new coach's scheme, give the
board the answer: scale by the team's true carries or targets per game that
season. For players on teams with a new head coach the change in week-1 MAE was
rushing +0.20 [-0.54, +1.06], WR -0.19 [-0.78, +0.36], TE +0.03 [-0.74, +0.72].
If knowing the volume exactly does not show up, a prior on it will not. This does
not test how a coach splits a backfield. nfl-data-py's own scheme prior also came
out near neutral on fantasy points (its EXPERIMENTS.md, "Coaching").

**Not matched to production:** no 0.2 share step, game environment or injury
report in the replayed board, and head coaches only, not play-callers.

**A bug found on the way.** `preseason` was decided by date, and 2026's week 1 was
recomputed on September 12th, still from 2025's games (`as_of_week` 0). The board
therefore treated it as in-season: half the disagreement with the market kept
instead of a quarter, touchdown calibration applied, alt parlays allowed. It
now also reads the season-long `exp_games` discount, which only the August path
writes. Recorded week-1 picks are left as they were.

## Playoffs (2026-12-30)

Before this the board stopped at week 18. Three questions had to be answered
before letting it pick in weeks 19-22.

**Are playoff stats as predictable?** Yes. Average miss of a player's own last
five games, 2019-2025, players with a real role (95% intervals resample games):

| Stat | Regular season | Playoffs |
|---|---|---|
| Receiving yards | 25.5 (n=16,006) | 26.6 [25.2, 28.1] (n=834) |
| Receptions | 1.79 (n=16,830) | 1.77 [1.68, 1.86] (n=865) |
| Rushing yards | 25.7 (n=6,960) | 24.4 [22.5, 26.5] (n=390) |
| Passing yards | 69.7 (n=3,528) | 66.5 [59.1, 74.8] (n=180) |

Rushing came in 8.9 yards under recent form in the playoffs against 3.3 in the
regular season. Rushing is not picked, so nothing was changed for it. The full
model, trained on seasons before 2025 and scored on the 2025 playoffs, was in line
(receptions 1.75 against 1.67), but 13 games cannot separate the two.

**Does the game model hold?** Yes. 89 playoff games, 2019-2025: margin missed by
10.2 against 10.3 in regular-season weeks 6-18, total by 10.9 against 10.8. The
market was better at both, as always. The Super Bowl gets no home edge.

**Can a board of one to six games correct itself?** No. The weekly fit needs 12
lines and below that the code used the raw gap. Weeks 16-17 of 2026 cut down to
playoff size, share of flagged receptions the full board also flagged:

| Games | Raw gap | Own fit | Earlier weeks' fit |
|---|---|---|---|
| 1 | 62% | 67% | 88% |
| 2 | 66% | 91% | 87% |
| 4 | 61% | 92% | 91% |
| 6 | 62% | 94% | 89% |

So playoff weeks use `model.PLAYOFF_FITS` and `PLAYOFF_OFFSETS`, measured on weeks
16-17 of 2026. Remeasure them before the 2027 playoffs. The slice is two weeks of
one season, and "earlier" was tested one way only, week 16 onto week 17.

None of this says the picks win: the record stood at 370-357, -6.3% ROI.

**Constants remeasured the same day.** From week 18 nfl-data-py blends yards and
catches with a fading average instead of the last five games. The archived week 16-17
projections were restated that way (add half the difference between the two averages)
and refitted. The same code on the unchanged projections gives back the old constants
to within 0.01 of slope, bar a few lines added since.

| Market | Slope, intercept before | After | Offset |
|---|---|---|---|
| Receiving yards | 0.909, 2.88 | 0.875, 3.72 | 0.72 to 0.71 |
| Receptions | 0.891, 0.04 | 0.876, 0.08 | 0.74, same |
| Rushing yards | 0.884, 3.33 | 0.840, 4.50 | 0.39, same |
| Passing yards | 1.293, -92.22 | 1.376, -111.06 | 0.0, same |

**Expect fewer, different picks from week 18.** Lines past the pick threshold on the
archived boards, before other rules: receiving 24 to 19 (week 16) and 19 to 11 (week
17); receptions 43 to 36 and 27 to 20. Of the new ones, 72 to 91% were flagged before.
The restated projections skip the depth-chart scaling, so week 18's real lines are the
first proper check.

## Mondays (2026-12-30)

FanDuel drops a game's props at kickoff, so the weekly correction was refitted on
fewer and fewer lines, and picks not yet locked were re-judged with it. By the last
game the receptions and receiving slopes had ranged from 0.58 to 1.05 (weeks 5-15; full
boards sit near 0.9) and weeks 6, 13 and 16 had fewer than 12 lines, so no
correction at all.

Tested on the archived lines of weeks 16 and 17, each game in turn playing the
Monday game. "Right" is the share of flags the full board agrees with:

| Corrected with | Receiving wk 16 / 17 | Receptions wk 16 / 17 |
|---|---|---|
| Nothing (under 12 lines) | 77% / 89% | 57% / 62% |
| Its own lines (before) | 80% / 94% | 71% / 64% |
| The other games' lines (now) | 89% / 100% | 91% / 100% |

**Shipped:** the correction also uses the last line of every game already played this
week, from `nfl_lines` (`tracking.played_lines`). Playoff weeks keep their constants.

Against results, week 16 only, 402 rows, intervals resample games:

- Against no correction, the probabilities are clearly better: log loss lower by
  0.23 [0.15, 0.31].
- Against a game's own lines they are level or better: 0.03 [-0.003, 0.09].
- **Flagged picks went the other way:** 31-12 on own lines, 40-27 on the week's, a
  gap of 12 points [-0.5, 23]. That is one week and just short of clear. The
  season's real last-game picks do not repeat it: those the week's correction would
  have kept went 24-25, those it would have dropped 10-11.

So this makes Monday follow the same rule as Sunday. It is not evidence of profit. If
own-game correction keeps winning on more archived weeks, that is a new pick rule to
test on every game, not a reason to use it only on Mondays.
