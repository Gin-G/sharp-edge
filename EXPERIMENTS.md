# Experiments — batter screen

Running log of hypotheses about the MLB batter screen, how to test them, and
what the tests said. The screen sits around a 65% hit rate; everything here is
an attempt to move that without gutting volume.

The code changes shipped alongside it are deliberately split into *on by
default* (a subtractive rule that encodes an observed failure) and *off by
default* (a new, volume-expanding rule that has to earn its place).

**Backtest run 1 is in** (2026-08-06, 125 days) — see [Results](#results). Short
version: the screen is 100% BvP, `hand_slump_edge` has never fired, the veto is
real but small, and the `hittable` bar shipped at 9.5 was roughly 1.5 H/9 too
loose to be worth anything.

**Defaults were updated on 2026-08-07** on the strength of that run — HITTABLE
moved to 11.00 H/9 / .310 BAA and `include_hittable_edge` turned on, taking the
screen from 2.7 to 12.5 picks/day at a higher hit rate (66.2% → 67.4%). See
[the applied table](#defaults-after-run-1--applied-2026-08-07) and
[run 2](#run-2--the-shipped-configuration-against-the-history).

---

## The observation that started this

2026-08-06. The screen picked two Cubs — Nico Hoerner and Pete Crow-Armstrong —
against Toronto and **Dylan Cease**. PCA got a hit in the 9th, Hoerner didn't;
Cease gave up 2 hits on the day. He'd recently taken a perfect game deep into a
start against a Red Sox team that had lost about 5 of its last 40.

The screen had no way to know any of that. It read the opposing starter through
exactly one number: **ERA over his last 3 starts**, and only for the
`hand_slump_edge`. The `bvp_edge` — which is what most picks actually fire on —
looked at the pitcher not at all.

ERA is the wrong lens for this bet. The prop settles on *did this batter record
a hit*, and ERA can be inflated by three solo homers while the pitcher holds the
lineup to four hits. That pitcher looks like a target under the old rule and is
in fact the worst possible matchup. Hit-suppression is the thing to measure.

---

## What changed in the code

### 1. The starter's contact line, over his last 3 starts

`_pitcher_gamelog_starts` now carries `hits` / `atBats` / `battersFaced` /
`baseOnBalls` / `strikeOuts` per start, and `_pitcher_form(pid, season, starts,
before)` turns a window into `era / ip / hits / h9 / baa / whip / k9`.
`starts=None` gives the season line for context.

Every row on the board gained: `p_l3_hits`, `p_l3_h9`, `p_l3_baa`,
`p_l3_whip`, `p_l3_k9`, `p_season_h9`, `p_season_baa`, `p_season_starts`.

Contact stats are `None`, never `0`, unless *every* start in the window
reported them — a game log missing the field must not read as a no-hitter.

### 2. Banding the starter — `_sp_band`

| Band | Rule (last 3 starts) | as shipped | after run 1 |
|---|---|---|---|
| `SHARP` | `h9 ≤ X` or `baa ≤ Y`, ≥2 starts | 6.50 / .210 | **unchanged** |
| `HITTABLE` | `h9 ≥ X` or `baa ≥ Y`, ≥2 starts | 9.50 / .270 | **11.00 / .310** |
| `NEUTRAL` | in between, or too few starts to judge | | |
| `UNKNOWN` | no contact line in the game log — nothing is vetoed | | |

League-average starters sit near 8.5 H/9 / .250 BAA. The original guess put both
bands a run-and-a-half of hits per nine off the middle, symmetrically. Run 1
kept the SHARP side and pushed the HITTABLE side much further out: hit
suppression turned out to be a tail effect, not a gradient, so a symmetric band
spent most of its volume on a flat stretch of the curve.

The `≥2 starts` requirement originally applied only to SHARP; run 1 extended it
to HITTABLE, which had been branding starters off a single outing.

### 3. Rule changes

- **`veto_sharp_sp=True` (ON by default).** A batter facing a `SHARP` starter is
  dropped from `picks` regardless of edge type — including BvP, which
  previously ignored the pitcher entirely. He stays on the board tagged
  `SHARP-SP`, and the UI shows the dropped set under "Held Back — Sharp
  Starter", so the veto is visible rather than silent.
- **`hand_slump_edge` widened, then narrowed.** "Slumping" now means giving up
  runs (ERA ≥ 5.00) *or* giving up hits (`HITTABLE`) — but never while
  suppressing hits. The ERA path survives; a hit-suppressing pitcher no longer
  qualifies through it. That is the Cease case, precisely.
- **`hittable_sp_edge` (ON by default since run 1, `include_hittable_edge=True`).**
  Hot bat vs. a `HITTABLE` starter, no BvP or career split required. This is the
  "someone batting .300 against a pitcher who's given up 24 hits in his last 3
  starts" idea. It shipped off, because it reaches far more of the board than
  the other two edges and hadn't earned that volume yet; run 1 says it has, at
  the retuned 11.00/.310 bars. It is now the screen's primary source of picks —
  1,200 of 1,493 over the backtest window — and renders under "Hot Bats vs
  Hittable Starters". Keeps its own `starts >= 3` floor, stricter than the
  band's.

### 4. Diagnostics

`GET /batters/pitcher-form?name=Dylan+Cease&starts=3` returns the last-N line,
the season line, the band, and the raw game log — the same numbers the screen
used, so a surprising pick (or a surprising absence) can be checked directly.

---

## Hypotheses

| # | Hypothesis | Test | Ships if |
|---|---|---|---|
| H1 | A starter's recent hit suppression predicts hit-prop outcomes at all | `eval` → "hit rate by SP form band" over the whole board | SHARP band's whole-board hit rate is clearly below HITTABLE's, CIs not overlapping |
| H2 | Vetoing SHARP starters raises the hit rate | `baseline` vs `baseline+veto` | veto is up on baseline, and the vetoed subset's own hit rate is materially below baseline |
| H3 | The BvP edge carries the current 65% | `bvp_only` vs `hand_slump_only` | diagnostic only — tells us where to spend effort |
| H4 | The 5-PA BvP floor is mostly noise | `bvp_pa8+veto`, `bvp_pa12+veto`, `sweep --param bvp_pa` | a higher floor beats `bvp_only+veto` without cutting volume below ~3 picks/day |
| H5 | Hot bat vs. a hittable starter is a real edge | `hot_vs_hittable+veto` vs `baseline` | hit rate at or above baseline **at much higher volume**, or clearly above at similar volume |
| H6 | Raw hits allowed is as good as a rate | `hot_vs_24hits_l3` / `hot_vs_30hits_l3` vs `hot_vs_hittable` | if the raw count wins, prefer it — it's easier to explain |
| H7 | The band thresholds are near-optimal | `sweep --param sharp_h9 / sharp_baa / hittable_h9 / hittable_baa` | pick the knee of the volume/hit-rate curve, not the peak |

### Reading the results

- **Hit rate alone is not the goal.** Any filter raises hit rate if it's allowed
  to cut volume to nothing. Judge on the volume/hit-rate curve, and on the
  Wilson CI the report prints — a 70% over 40 picks and a 70% over 400 picks
  are not the same claim.
- **The baseline in the report is the rules as they were**, recomputed from raw
  columns, so it's an apples-to-apples comparison on identical boards.
- **Don't tune to the third decimal.** A season is ~120 slates; the whole board
  is large but any single variant's decided-pick count is what sets the error
  bar.

---

## How to run it

The MLB endpoints (`statsapi.mlb.com`, `baseballsavant.mlb.com`,
`baseball-reference.com`) are blocked from the Claude Code sandbox by egress
policy, so this has to run somewhere with open network — a GitHub Actions
runner, a terminal, or the k8s pod.

Run 1 took ~25 min end to end on a laptop: ~2.5 min for the 2026 Statcast
scrape (2024/2025 came from the parquet cache) and ~10 s per slate after that.
Two dates are skipped with "no games" — the All-Star break, 2026-07-13 and
2026-07-15.

### GitHub Actions (easiest)

Actions → **Batter screen backtest** → Run workflow.

- First run: `mode=build+eval`, `start=2026-04-01`. Slow — it scrapes three
  Statcast seasons plus a slate a day — but the boards are cached, so
  every later run is fast.
- After that: `mode=eval` (seconds) or `mode=sweep` to scan a threshold.
- Results land in the run's job summary; boards and `report.txt` are uploaded
  as an artifact.

### Local terminal

```bash
cd backend
pip install -r requirements.txt && pip install --no-deps -e .

python scripts/backtest_batters.py build --start 2026-04-01
python scripts/backtest_batters.py eval
python scripts/backtest_batters.py sweep --param sharp_h9 --lo 5.0 --hi 9.0 --step 0.25
python scripts/backtest_batters.py sweep --param hits_l3 --lo 14 --hi 34 --step 2
```

Boards default to `~/.sharp-edge/backtest/batters` (`--dir` to move them).
`build` is resumable — a date already written is skipped unless `--force`.

### How the harness works

`build` replays each date through `screen_for_date` with **every gate off**, so
it captures the whole board rather than just the picks the current rules would
have made, then joins each row to the box-score outcome (started / PA / hits)
under the exact settlement rules `tracking.resolve_pending` uses — non-starters
and zero-PA batters are VOID and leave the denominator.

`eval` recomputes every variant from **raw metric columns**, not from the stored
boolean edge flags. That's what makes thresholds free to vary at eval time
without rebuilding boards, and what keeps the `baseline` variant honest after
the production rules changed underneath it.

---

## Results

Fill in from the workflow's job summary. One row per run; keep the old rows.

### Run 1 — 2026-08-06, boards 2026-04-01 → 2026-08-05, sha `2dc3569`

125 days, 42,569 batter-games. Slate-wide hit rate (every batter on every
board, no filter at all): **60.6%**. Run locally, not in CI.

| variant | picks | decided | hit% | 95% CI | /day | Δ vs baseline |
|---|---|---|---|---|---|---|
| baseline | 398 | 376 | 64.9 | 59.9–69.5 | 3.5 | — |
| baseline+veto | 293 | 278 | 66.2 | 60.4–71.5 | 2.7 | +1.3 |
| bvp_only | 398 | 376 | 64.9 | 59.9–69.5 | 3.5 | +0.0 |
| bvp_only+veto | 293 | 278 | 66.2 | 60.4–71.5 | 2.7 | +1.3 |
| hand_slump_only | **0** | 0 | — | — | 0.0 | — |
| bvp_pa8+veto | 96 | 93 | 65.6 | 55.5–74.5 | 1.5 | +0.7 |
| bvp_pa12+veto | 20 | 20 | 70.0 | 48.1–85.5 | 1.1 | +5.1 |
| hot_vs_hittable | 2534 | 2105 | 64.7 | 62.6–66.7 | 22.4 | −0.2 |
| hot_vs_hittable+veto | 2534 | 2105 | 64.7 | 62.6–66.7 | 22.4 | −0.2 |
| hot_vs_24hits_l3 | 168 | 139 | 68.3 | 60.2–75.5 | 3.4 | +3.4 |
| hot_vs_30hits_l3 | 1 | 1 | 0.0 | 0.0–79.3 | 1.0 | −64.9 |
| hot330_vs_hittable | 1821 | 1516 | 63.9 | 61.5–66.3 | 16.1 | −1.0 |
| all_edges+veto | 2674 | 2233 | 64.8 | 62.8–66.7 | 22.3 | −0.1 |

Whole-board hit rate by SP form band:

| band | decided | hit% | 95% CI |
|---|---|---|---|
| SHARP | 8006 | 58.8 | 57.7–59.9 |
| NEUTRAL | 10082 | 61.3 | 60.3–62.2 |
| HITTABLE | 10033 | 61.3 | 60.3–62.2 |
| UNKNOWN | 1656 | 60.5 | 58.1–62.8 |

Vetoed subset (baseline picks facing a SHARP starter): **105 picks, 98 decided,
61.2%** (CI 51.3–70.3).

#### The control the variant list was missing

Every variant above compares against `baseline`, but `baseline` is itself a
filter. The number that says whether *any* of this is an edge is **the hot bat
with no pitcher filter at all**:

| variant | picks | decided | hit% | 95% CI | /day | Δ vs hot_only |
|---|---|---|---|---|---|---|
| everyone (whole board) | 42569 | 29777 | 60.6 | 60.0–61.1 | 340.6 | −2.1 |
| **hot_only** | 8728 | 7262 | **62.7** | 61.5–63.8 | 70.4 | — |
| hot_only+veto | 6339 | 5288 | 63.5 | 62.2–64.8 | 51.5 | +0.8 |
| baseline (= BvP) | 398 | 376 | 64.9 | 59.9–69.5 | 3.5 | +2.2 |
| hot+hittable h9≥9.5 (shipped) | 2534 | 2105 | 64.7 | 62.6–66.7 | 22.4 | +2.0 |
| hot+hittable h9≥11 | 1269 | 1038 | 67.8 | 64.9–70.6 | 11.8 | +5.1 |
| hot+hittable h9≥12 | 849 | 691 | 69.0 | 65.5–72.4 | 7.9 | +6.3 |
| hot+hits_l3≥20 | 965 | 794 | 68.4 | 65.1–71.5 | 9.3 | +5.7 |

Being a hot bat is worth +2.1 on its own. **The entire BvP edge is worth another
+2.2, with overlapping CIs, on 376 decided picks.**

#### Dose-response: hot bats only, by the starter's last-3 H/9

| H/9 bin | decided | hit% | 95% CI |
|---|---|---|---|
| ≤ 6.5 | 1455 | 61.4 | 58.8–63.8 |
| 6.5–8.0 | 1218 | 59.8 | 57.0–62.5 |
| 8.0–9.5 | 1205 | 63.7 | 61.0–66.4 |
| 9.5–11.0 | 961 | 61.7 | 58.6–64.7 |
| **11.0–12.0** | 378 | **66.4** | 61.5–71.0 |
| **> 12.0** | 649 | **68.7** | 65.1–72.2 |

This is a **tail effect, not a gradient**. The middle four bins are flat and
non-monotone; only genuinely battered starters separate. That is why the shipped
9.5 bar buys almost nothing — it spends most of its volume on the flat region.

#### Split-half, to check for post-hoc threshold fitting

`h9≥11` and `h9≥12` were picked off a sweep, so they need an out-of-sample
check. Split at 2026-06-02 (62d / 63d):

| variant | 1st-half dec | 1st half | 2nd-half dec | 2nd half | drift |
|---|---|---|---|---|---|
| hot_only (control) | 3430 | 62.2 | 3832 | 63.1 | +0.9 |
| baseline (BvP) | 182 | 60.4 | 194 | 69.1 | **+8.7** |
| baseline+veto | 138 | 60.1 | 140 | 72.1 | **+12.0** |
| hot+hittable h9≥9.5 | 810 | 64.3 | 1295 | 64.9 | +0.6 |
| hot+hittable h9≥11 | 439 | 67.4 | 599 | 68.1 | +0.7 |
| hot+hittable h9≥12 | 296 | 68.6 | 395 | 69.4 | +0.8 |
| hot+hits_l3≥20 | 335 | 71.0 | 459 | 66.4 | −4.6 |

The h9 rules reproduce almost exactly across halves. **The BvP edge does not** —
its 64.9% season number is the average of a 60.4% half and a 69.1% half.

#### Is the h9≥11 effect just extra plate appearances?

A bad starter means a longer inning, and a "records a hit" prop is mechanically
easier with a 5th plate appearance. If that were the whole story the rule would
be a game-length bet wearing a matchup costume. It isn't:

| H/9 bin | decided | hit% | mean PA |
|---|---|---|---|
| ≤ 6.5 | 1455 | 61.4 | 4.10 |
| 6.5–8.0 | 1218 | 59.8 | 4.09 |
| 8.0–9.5 | 1205 | 63.7 | 4.17 |
| 9.5–11.0 | 961 | 61.7 | 4.11 |
| 11.0–12.0 | 378 | 66.4 | 4.22 |
| > 12.0 | 649 | 68.7 | 4.22 |

Mean PA moves 4.10 → 4.22 across the whole range — nowhere near enough to carry
6 points of hit rate. Holding PA fixed, the gap survives:

| PA | h9<11 decided | hit% | h9≥11 decided | hit% | diff |
|---|---|---|---|---|---|
| 3 | 608 | 42.3 | 95 | 43.2 | +0.9 |
| 4 | 2718 | 60.2 | 559 | 65.1 | **+4.9** |
| 5 | 1275 | 76.4 | 320 | 80.3 | **+3.9** |

So roughly +4 points of the ~+5 to +6 is a genuine per-plate-appearance quality
effect, not a game-length artifact. (The 3-PA row is flat, but n=95.)

**Conclusions:**

- **H1 — partially supported.** Restricted to `starts ≥ 3`, the band means are
  SHARP 58.9% (57.7–60.0) / NEUTRAL 61.1% (60.0–62.2) / HITTABLE 61.6%
  (60.6–62.7). SHARP separates from both with disjoint CIs, so recent hit
  suppression genuinely predicts hit props. **HITTABLE does not separate from
  NEUTRAL at all** at the shipped 9.5 bar. The premise holds at the sharp end
  and fails at the hittable end.
- **H2 — not supported as specified.** The bar was "veto up on baseline *and*
  the vetoed subset materially below baseline." It's up (+1.3), but the vetoed
  picks hit 61.2% with a CI of 51.3–70.3 that covers the 64.9% baseline. On the
  whole board the veto is worth +0.8 (62.7 → 63.5). Real, directionally right,
  much smaller than the branch assumed.
- **H3 — confirmed, decisively.** `hand_slump_edge` fired **0 times in 125
  days**. `baseline` and `bvp_only` are identical row for row (398 picks, 244W /
  132L). The screen is 100% BvP and the hand+slump half is decoration, exactly
  as suspected. The `.400 vs hand over 50 PA` bar is unreachable in practice.
- **H4 — the floor isn't the problem; the edge is.** The `bvp_pa` sweep has no
  trend (63.8 at 4, 66.2 at 5, 66.7 at 6, 63.5 at 9, 72.3 at 10, 55.6 at 14) —
  noise once n collapses past ~7 PA. The ship criterion (beat `bvp_only+veto`
  without falling under ~3 picks/day) is met by nothing: every floor above 5
  drops below 2.1/day. The real finding is upstream — BvP is +2.2 over "any hot
  bat" and swings 8.7 points between halves.
- **H5 — supported, but only far above the shipped threshold.** At h9≥9.5 the
  edge is +2.0 over the hot-only control at 22.4/day, which is volume at the
  control's own hit rate — not an edge. At h9≥11 it's 67.8% at 11.8/day (+5.1,
  CIs disjoint from control) and split-half stable. **This is the most robust
  result in the experiment.**
- **H6 — raw hits works, but doesn't win.** `hits_l3≥20` is 68.4% at 9.3/day,
  comparable to h9≥11 and overlapping it heavily (587 of 849/965 rows shared).
  But it drifts −4.6 across halves where the rate drifts +0.8. H6 said prefer
  the raw count *if it wins*; it doesn't, so keep the rate.
- **H7 — rejected for SHARP, and the HITTABLE bar is badly misplaced.** The
  `sharp_h9` sweep is flat from 5.0 to 9.0 (64.3–66.4, no knee) and `sharp_baa`
  likewise (64.0–66.4) — those thresholds barely matter because they only gate
  398 baseline picks. The `hittable_h9` sweep *does* have a knee, at roughly
  10.75–11.0, and the shipped 9.5 sits well below it.

**Bug found while reading the boards:** `_sp_band` gates SHARP on
`min_sharp_starts` but leaves HITTABLE ungated, so a pitcher bands HITTABLE off
a single bad start — 2,147 of 14,359 HITTABLE rows (15%) have fewer than 3
starts. It doesn't change the conclusion (restricting to `starts ≥ 3` moves
HITTABLE from 61.3% to 61.6%) because `hittable_sp_edge` applies its own
`starts >= 3` check, but the band label is wrong on the board and in
`GET /batters/pitcher-form`.

**Caveat that outranks all of the above:** these are hit rates, not ROI. At −160
break-even is 61.5%, which the 60.6% slate-wide rate already sits below and the
64.9% baseline barely clears. The h9≥11 rule's 67.8% is the first number here
with real margin in it — but none of this is ranked until prices are attached.

---

## Defaults after run 1 — APPLIED 2026-08-07

| # | Change | Status | Evidence |
|---|---|---|---|
| 1 | `MIN_HITTABLE_H9` **9.50 → 11.00** | **applied** | Knee of the `hittable_h9` sweep; +5.1 over the hot-only control with disjoint CIs; split-half drift +0.7 |
| 1b | `MIN_HITTABLE_BAA` **.270 → .310** | **applied** | Forced by #1 — see below. Knee of the `hittable_baa` sweep (68.2% at 9.3/day standalone) |
| 2 | `include_hittable_edge` **False → True** | **applied** | 67.4% at 12.5/day vs 66.2% at 2.7 for BvP alone |
| 3 | Gate HITTABLE on `min_sharp_starts` in `_sp_band` | **applied** | 15% of HITTABLE rows came off 1–2 starts; the label was wrong on the board and in the API |
| 4 | `veto_sharp_sp` — keep `True` | unchanged | SHARP separates on the whole board (58.9% vs 61.1/61.6, disjoint CIs). Small (+0.8) but free |
| 5 | `MAX_SHARP_H9` / `MAX_SHARP_BAA` — keep 6.50 / .210 | unchanged | Both sweeps flat, no knee. No evidence to move them either way |
| 6 | `hand_slump_edge` — remove, or drop `min_hand_avg` to ~.290 | **not done** | Fired 0 times in 125 days. Dead as configured, but the replacement bar is untested — left for a run 2 |
| 7 | BvP thresholds | **not done** | +2.2 over "any hot bat" with overlapping CIs and 8.7 points of split-half drift. Needs more seasons, not a new threshold |

### Why both HITTABLE bars had to move

The recommendation as first written moved only `MIN_HITTABLE_H9`, and that
would have been close to a no-op. The band is an **OR**, and over these boards
`h9 ≥ 11.0` is a strict *subset* of `baa ≥ .270` — every starter clearing the
H/9 bar also clears the BAA bar, so the BAA arm stays binding and keeps
selecting the population the H/9 change was meant to exclude:

| rule | picks | /day | hit% | 95% CI |
|---|---|---|---|---|
| h9 ≥ 11 only (what was measured) | 1269 | 11.8 | 67.8 | 64.9–70.6 |
| **h9 ≥ 11 OR baa ≥ .270 (naive apply)** | 2421 | 21.6 | **65.0** | 62.9–67.0 |
| h9 ≥ 11 OR baa ≥ .300 | 1390 | 12.8 | 66.8 | 64.0–69.5 |
| **h9 ≥ 11 OR baa ≥ .310 (shipped)** | 1288 | 11.8 | **67.7** | 64.9–70.5 |

Applying #1 alone would have landed on the second row — 65.0% at 21.6/day,
statistically indistinguishable from the 9.5 bar it replaced. .310 is the knee
of the `hittable_baa` sweep and the value at which the two arms select the same
population again.

Why 11.0 and not 12.0: 12.0 scores marginally better (69.0% vs 67.8%) at 7.9
picks/day against 11.8. The rates sit inside each other's CIs while the volume
differs by 50%, and 11.0 is at the sweep's knee rather than out on the thin end
where a post-hoc pick is most likely to be fitting noise.

---

## Run 2 — the shipped configuration against the history

Same 125 days of boards, no rebuild. Every variant is recomputed from raw
columns, so this is an apples-to-apples comparison on identical slates.

| configuration | picks | decided | /day | hit% | 95% CI |
|---|---|---|---|---|---|
| slate-wide (no filter at all) | 42569 | 29777 | 340.6 | 60.6 | 60.0–61.1 |
| hot bat only (no pitcher filter) | 8728 | 7262 | 70.4 | 62.7 | 61.5–63.8 |
| **pre-branch** — hot + BvP | 398 | 376 | 3.5 | 64.9 | 59.9–69.5 |
| **branch as shipped** — + SHARP veto | 293 | 278 | 2.7 | 66.2 | 60.4–71.5 |
| branch with hittable ON at 9.5/.270 | 2674 | 2233 | 22.3 | 64.8 | 62.8–66.7 |
| **applied config** — 11.0/.310, edge ON, veto ON | 1493 | 1241 | 12.5 | **67.4** | 64.8–70.0 |

Split-half (cut at 2026-06-02), to show the new config isn't a fitted artifact:

| configuration | 1st-half dec | 1st half | 2nd-half dec | 2nd half | drift |
|---|---|---|---|---|---|
| pre-branch (hot + BvP) | 182 | 60.4 | 194 | 69.1 | **+8.7** |
| branch as shipped (+veto) | 138 | 60.1 | 140 | 72.1 | **+12.0** |
| hittable ON at 9.5/.270 | 881 | 64.4 | 1352 | 65.0 | +0.6 |
| **applied config** | 540 | 66.7 | 701 | 68.0 | **+1.3** |

The applied config is 2.5 points above the pre-branch screen and 1.2 above the
branch as it shipped, at **4.6× the pick volume** of the latter — and it is far
more stable across halves than either, because the volume is no longer coming
from a 20-pick BvP sample.

### The change is purely additive

It drops nothing the current rules pick:

| | picks | decided | hit% | 95% CI |
|---|---|---|---|---|
| kept (picked by both) | 293 | 278 | 66.2 | 60.4–71.5 |
| dropped by the new rules | **0** | 0 | — | — |
| added by the new rules | 1200 | 963 | **67.8** | 64.8–70.7 |

The added picks hit *better* than the retained ones, which is the cleanest
statement of the run-1 result: the hittable-starter edge is a better rule than
BvP, and BvP was only ever contributing ~3 picks a day.

### What the change costs: correlated picks

The old screen picked individual batters on their personal BvP history. The new
one picks *whole lineups against one bad starter* — the first live slate run
under it returned 8 Red Sox against Luis Castillo out of 17 picks. That's a
portfolio property worth stating explicitly:

| config | picks | /day | distinct date×SP groups | max on one SP | mean | % of picks in a group of 5+ |
|---|---|---|---|---|---|---|
| old (BvP + veto) | 293 | 2.7 | 258 | 2 | 1.14 | 0% |
| **applied config** | 1493 | 12.5 | 631 | **8** | 2.37 | **19%** |

Those stacks resolve *better* than the config average, not worse — 23 groups of
5 or more, mean within-group hit rate 70.8%, four that went a perfect 5-for-5,
and **none that lost every pick**. So this isn't a hidden loss, but it is a real
change in variance: within-group hit rates have a 20.9-point standard deviation,
and one starter having a good night now moves the whole day. Expect the daily
track record to swing much harder than the old 2.7-picks-a-day screen did, at
the same or better long-run rate.

> **Caveat on the band table in `eval`.** `p_form` is a *stored* column, written
> at build time, so the "hit rate by SP form band" breakdown still reflects the
> 9.5/.270 bands and the ungated HITTABLE. Every other number recomputes from
> raw columns and does pick up the new thresholds. Rebuild with `--force` before
> reading that table again.

---

## After a rule change ships

Persisted picks carry the rules that were live when they were written, so the
track record mixes generations after any change.

Only the owner can start one: "Rebuild history" on the site when signed in, or
from a shell with cluster access, by the service's in-cluster name:

```bash
kubectl port-forward -n sharp-edge svc/sharp-edge-backend 8000 &
curl -X POST http://localhost:8000/picks/backfill \
  -H 'host: sharp-edge-backend:8000' \
  -H 'content-type: application/json' \
  -d '{"start":"2026-04-01","screens":["batter"]}'

curl https://sharp-edge.nickknows.net/api/picks/backfill/status
```

It re-screens with whatever defaults are **compiled into the deployed image**,
so deploy before you backfill or you will regenerate history under the old
rules.

### What the backfill actually does — corrected 2026-08-07

This section used to claim `start_backfill` "regenerates the range
unconditionally." **It does not, and it cannot.** Running it revealed:

- `_do_backfill` calls `persist_screen_result(...)` **without `replace=True`**,
  so nothing is deleted.
- `insert_picks` is `ON CONFLICT (screen, pick_date, batter_id) DO NOTHING`.
- Even with `replace=True`, `delete_picks` defaults to `unresolved_only=True`,
  so settled outcomes are deliberately immutable.

So a backfill is **additive**. It fills in picks the current rules make that
history doesn't have; it never removes picks the current rules would no longer
make. After the 2026-08-07 run the batter history holds 1,600 picks in range:
1,493 that the current rules produce, plus **107 stale BvP picks** from before
the SHARP veto that the current rules reject. Those 107 hit 63.7% and drag the
reported rate from 67.5% to 67.2%.

Truly regenerating settled history needs a deliberate delete first — there is
no endpoint for it, by design.

### Backfill run, 2026-08-07 — production vs. the backtest

128 days, 1,209 picks written, 0 errors, ~24 min. The backtest predicted
production almost exactly:

| | picks | decided | hit% |
|---|---|---|---|
| backtest prediction (current rules) | 1493 | 1241 | 67.4 |
| **production, current-rule picks** | **1493** | **1242** | **67.5** |
| production, stale pre-veto picks | 107 | 102 | 63.7 |
| production, everything in range (what the UI shows) | 1600 | 1344 | 67.2 |

Whole-history batter track record after the run: **1,630 picks, 67.3%** — up
from 408 picks at 65.4%. By tag: `HOT+HITTABLE` 1,220 picks at 68.0%, `BvP` 410
at 65.6%.

> Operational note: the endpoint could not do this. The backfill runs as a
> background thread in the API process, which is capped at 1 CPU and has a
> liveness probe with the default **1-second** timeout. The thread starves the
> event loop, `/health` stops answering, and the kubelet SIGKILLs the pod
> (exit 137) about 90 seconds in — the backfill kills its own pod. This run was
> done by pointing the same `tracking.start_backfill` code path at the
> production DB over `kubectl port-forward`. Worth fixing the probe
> (`timeoutSeconds: 5`, `failureThreshold: 5`) before relying on the endpoint.

---

## Run 3 — 2026-08-18: the screen was the problem

Boards 2026-04-01 → 2026-08-09 (129 days, 30,783 settled rows), plus 12 days of
FanDuel closing snapshots for prices. Objective is the parlay's: **sweep rate**,
the share of days where every leg won, since that is the only outcome a parlay
pays on.

The question was "which two legs are most likely to win". The answer turned out
to be "not the ones the screen was picking".

### The headline

One batter per game, ranked by `model_p`:

| pool | 1 leg | 2 legs | per leg |
|---|---|---|---|
| full screen (what was shipping) | 71.0% | 49.6% | 70.5% |
| screen minus the SHARP veto | 71.8% | 49.2% | 69.9% |
| hot bat only | 73.4% | 52.8% | 72.8% |
| edge tags only, no hot-bat requirement | 70.3% | 47.7% | 69.1% |
| **whole board, no filter** | **78.3%** | **58.1%** | **77.1%** |

Split halves: 56.2% / 60.0% for the board against 47.3% / 51.6% for the screen.
By month the board wins or ties every one — April 70.0/57.1, May 51.6/35.5,
June 63.3/63.3, July 51.7/42.3, August 55.6/55.6. Nothing about it is a lucky
cut of the sample.

### Why — the two filters were pulling opposite ways

`recent_avg`, the hot-bat gate, is not monotone in the outcome, which is the
tell that it is noise:

| recent_avg (>= 10 AB) | n | hit% |
|---|---|---|
| under .200 | 7,138 | 61.3 |
| .200–.250 | 4,321 | 61.6 |
| .250–.300 | 4,644 | 62.7 |
| .300–.350 | 3,539 | 64.4 |
| .350+ | 3,961 | **61.1** |

`vs_hand_avg` — career average against the hand, already the model's dominant
term at roughly ten times the weight of the next feature — is clean:

| vs_hand_avg | n | hit% |
|---|---|---|
| under .230 | 6,674 | 52.4 |
| .230–.260 | 12,150 | 59.9 |
| .260–.280 | 7,686 | 65.1 |
| .280–.300 | 3,120 | 65.8 |
| .300–.320 | 786 | 71.8 |
| .320+ | 358 | 74.6 |

The screen was gating hard on the noisy one and letting the real one break
ties. Filtering on the *pitcher* is worse still: requiring a battered starter
(L3 BAA >= .250) drops the two-leg sweep to 52.0%, and L3 H/9 >= 8 to 56.7%.

### The part the hit-rate framing hid: price

129 days of outcomes against 12 days of closing snapshots. Median leg price and
the resulting median parlay, one batter per game:

| rule | median leg | 2-leg parlay |
|---|---|---|
| screen picks, by `model_p` | -250 | **-104** |
| whole board, by `model_p` | -185 | **+130** |
| whole board, by shortest price | -350 | -157 |

The old card was not a good bet at a bad price — at those prices it was a
**losing bet**, and the sweep rate on its own could never show that. "Hot bat
versus battered starter" is a story the book prices too, so the screen was
paying a premium for exactly the narrative it was selecting on.

Full frontier on the new rule (sweep from 129 days, price from the snapshots):

| legs | sweep | median parlay | EV/$1 |
|---|---|---|---|
| 1 | 80.6% | -177 | +0.26 |
| **2** | **58.9%** | **+130** | **+0.36** |
| 3 | 41.7% | +216 | +0.32 |
| 4 | 29.9% | +370 | +0.41 |

Against the retired screen at the same prices: 1 leg -0.02, 2 legs -0.03.

### Two things that did *not* survive contact

**A probability gate earns nothing.** Re-measured against the ranked board
rather than against screen qualifiers, where 0.68 was originally fit:

| gate | days played | 2-leg sweep | halves |
|---|---|---|---|
| none | 129 | 58.9% | 62.5% / 55.4% |
| >= 0.70 | 124 | 58.9% | 61.9% / 55.7% |
| >= 0.72 | 91 | 60.4% | 67.6% / 55.6% |
| >= 0.74 | 31 | 48.4% | 28.6% / 54.2% |

`MIN_PICK_PROBABILITY` is now `None`. The 0.72 row is the trap — a point and a
half for sitting out 38 days, with halves twelve points apart.

**The Platt correction had to go.** It existed to fix a selection effect in the
*screen's* sub-population. Bets now come from the board, so the effect is gone,
and the raw logistic is honest across it: 50.9/49.8, 57.7/57.3, 62.5/63.2,
67.0/67.1, 71.5/72.8 (predicted/actual). At the top two it reads 74.4% against
76.7% actual — about two points conservative, which is the safe direction.
Refitting Platt on the top-8 pool returns (0.4849, 0.4913) and makes it *worse*,
dragging the top-2 estimate down to 73.3%.

### One thing the backtest could not have told us

Historical boards are built from the boxscore, so every row is a batter who
actually played. **Live, the board is `_roster_batters` — the entire active
roster**, bench included. With the hot-bat gate removed, nothing was left that
answered "does this man start", and the top of a live board could be a backup
with a flattering career split.

`recent_ab >= 10` is now a **playing-time** floor, kept explicitly separate from
the hot-hand rule it used to be welded to. It costs one day of the sample and
nothing in accuracy (59.4% two-leg, 77.3% per leg), and leaves 234 of 258 chosen
legs unchanged. It is a guard, not a selector.

### Shipped

Replaying the shipped code path over the 129 days: **59.7% sweep, 77.5% per
leg**, against 49.6% / 70.5% before.

Caveats worth keeping in view: outcomes come from 129 days but prices from 12,
so the two halves of the EV table are not measured on the same slates; and the
price comparison assumes the median leg is representative. The odds archive now
records `model_p` for every board row (plus `vs_hand_pa` and `p_l3_k9`, without
which it could not reproduce the model from its own columns), so the next pass
can measure this on matched days instead.

### Three attempts to push the sweep rate higher — all failed

Recorded so they aren't retried. All held out: each half scored by a model that
never saw it, one batter per game, `recent_ab >= 10`.

**1. A better ranking model.** The shipped logistic uses raw `vs_hand_avg` at
roughly ten times the weight of anything else. Regressing it toward league
average by `vs_hand_pa`, and adding the rest of the pitcher block, both hurt:

| feature set | held-out A | held-out B | pooled | per leg |
|---|---|---|---|---|
| shipped (in-sample fit) | 62.5% | 56.2% | 59.4% | 77.3% |
| `vs_hand_avg` raw, alone | 59.4% | 60.9% | 60.2% | 77.7% |
| shrunk k=100 | 57.8% | 51.6% | 54.7% | 75.4% |
| shrunk k=250 | 54.7% | 51.6% | 53.1% | 74.6% |
| shipped four features, refit | 59.4% | 57.8% | 58.6% | 76.6% |
| `vs_hand_avg` + `recent_ab` + `p_l3_h9` | 62.5% | 59.4% | **60.9%** | 77.7% |

Shrinkage fails because career PA is not an error term here — elite bats have
both a high average and a long record, so regressing by sample size mostly
reorders on career length, which is noise. The full pitcher block fails on
collinearity: fit together, `p_l3_baa` lands at −0.216 and `p_l3_h9` at +0.188,
a large cancelling pair that is fitting the residual.

The best row is +1.5 points on the shipped model — about two days. Paired
day-by-day it is nothing: 76 sweeps against 78, discordant 10/12, **McNemar
p = 0.83**, and the two rules pick identical cards on 106 of 128 days. The
ranking is at the ceiling these features support.

**2. Sizing the card by how strong the second leg is.** There is no signal to
condition on — leg 2's own probability does not predict the pair sweeping, and
what little it does say points the wrong way:

| leg-2 probability | n | pair sweeps | leg 2 alone wins |
|---|---|---|---|
| 0.70–0.73 | 80 | 63.7% | 76.2% |
| 0.73–0.76 | 36 | 52.8% | 77.8% |

Dropping to one leg when leg 2 is weak does raise the share of days where the
whole card wins — to 65.6% at a 0.72 bar, 78.9% always-single — but that is
arithmetic, not skill: fewer legs win more often. It costs money in the same
motion, EV/$1 falling +0.366 → +0.320 → +0.235. **Counting "days that went
100%" rewards shrinking the bet, so it cannot be the objective on its own; it
is only meaningful at a fixed leg count.**

**3. Same-game correlation.** `bundle.build` de-duplicates on `pitcher_id`, so
two batters in one game on opposite sides can both make the card — an SGP the
book prices below the product of its legs. Real, but small: the two legs share
a start time on 10 of 128 days (7.8%, and that is an upper bound, since games
kick off simultaneously). Those days swept 50.0% against 60.2% for the rest,
on n=10. Nothing to act on, and no clean game id on the boards to act with —
`(date, game_time)` collides, resolving only 946 of 1,257 groups to a single
pairing.

### Card sizing — 2026-08-20

A fixed two-leg card was leaving money on the table in one direction and
risking it in the other. On real closing prices it came back **plus on 8 of 12
days and minus (-102 to -129) on the other 4**, because some slates price both
top batters at -240 or shorter.

**A probability bar cannot size the card.** The model's top ten span 71.5% to
70.0% — a point and a half — so a bar is a knife edge, not a filter:

| bar | median qualifying | days with >= 6 | avg legs | sweep |
|---|---|---|---|---|
| 0.68 | 14 | 93% | 5.8 | 18.8% |
| 0.70 | 6 | 62% | 5.1 | 25.8% |
| 0.71 | 4 | 23% | 3.9 | 39.1% |
| 0.72 | 2 | 4% | 2.7 | 51.6% |
| 0.73 | 1 | 0% | 2.2 | 55.5% |
| (always 2) | — | — | 2.0 | 59.4% |

"Six batters qualified" does not mean six good bets. Below the top two the
board is flat — ranks 3 through 8 hit 69.8, 70.6, 72.2, 69.0, 68.8, 69.6 over
129 days, indistinguishable from each other, against 78.9% and 75.8% for ranks
1 and 2. Every leg past the second is a ~70% leg whatever its rank, so each one
multiplies the sweep rate by about 0.7 and a six-leg card lands near 20%.

**So extra legs are a price decision, not a quality one.** The card takes the
top two on probability — the only two ranks the model can separate — and then
every other leg that pays for the risk it adds, judged on ``model_p * decimal``:
the leg's EV, written so the reason shows. A 70% leg at -475 multiplies the
payout by 1.24 while costing 30% of the ticket (0.70 x 1.24 = 0.87, it takes
more than it gives); the same read at -105 scores 1.38. Since that pool is flat
in probability, picking on price is free.

**No cap, and the bar does the sizing.** Break-even is far too loose a
definition of "qualifies" — the model reads most of the board near 70% while
the market prices those names nearer 63%, so a bar at 1.0 admits ten to
fourteen legs and the card becomes the whole board. Measured over the priced
days, with the two-leg floor always applied:

| bar | median legs | range | est. sweep |
|---|---|---|---|
| 1.00 | 10 | 3–14 | ~3% |
| 1.05 | 5 | 2–7 | ~21% |
| **1.10** | **3** | **2–5** | **~42%** |
| 1.15 | 2 | 2–4 | ~60% |
| 1.25 | 2 | 2–2 | ~60% |

1.10 ships: a good slate produces the five-leg card, a thin one still produces
two. Sweep there is estimated, not measured — 78.9% x 75.8% for the top two and
~70% per leg after, since the board below rank 2 is flat. Replayed over every
priced day it gives 2 to 5 legs, median 4, plus money on 13 of 14.

This is a deliberate trade against sweep rate, made by the owner: a five-leg
card lands about one day in five, and pays several times what two legs pay.
`MIN_LEG_VALUE` in `bundle.py` is the knob.

**No padding to reach a plus price.** An earlier version extended the card
until it cleared +100. That was wrong: on a slate where the top two are both
-300 and nothing qualifies, the only way to reach +100 is a -475 leg scoring
0.87 — buying the plus sign by making the bet worse. A short, minus-money card
is now an allowed and honest outcome (2026-08-17, -105); the price is on the
card so it is visible rather than silently padded.

### What to watch

`batter_simple` is still shadow-recording the original rules, and the pick list
is still tracked, so the live head-to-head continues. The thing to watch is
whether the live per-leg rate lands near 77% — if it lands near 70%, the
suspect is the roster/lineup gap above, not the ranking.

---

## Open questions / not yet tried

- **Bullpen quality.** *(Answered Dec 2026: no signal, see below.)* The starter goes 5–6 innings; two of a batter's four
  plate appearances are often against relievers. A team-level bullpen BAA over
  the last 7 days is the obvious next feature, and nothing in the screen looks
  at it.
- **Lineup slot.** *(Answered Dec 2026: priced in once posted, see below.)* Leadoff gets ~4.6 PA, ninth gets ~3.7. That is a large
  difference in the probability of *any* hit, and the board ignores it
  entirely. Probable lineups aren't posted at warm-up time for every game, but
  a batter's recent average slot is a decent stand-in. **Promoted to the top of
  this list by run 3**: now that picks are ranked off the whole board rather
  than a hot-bat filter, plate appearances are the largest thing the model
  still cannot see, and `recent_ab >= 10` is only a crude stand-in for it.
- **Park and weather.** Coors vs. a cold night in Cleveland is not the same bet.
- ~~**The `.400 vs hand over 50 PA` bar looks near-impossible.**~~ **Answered by
  run 1: it fired 0 times in 125 days.** The screen is BvP-only in practice.
  Either drop `hand_slump_edge` or drop the bar to ~`.290` and re-test — but
  note that the "slump" half of it is now also suspect, since the H/9 dose-
  response says there's no signal until a starter is genuinely battered.
- **BvP sample size generally.** ~~5 PA is 2-for-5.~~ **Answered, and it's worse
  than "the floor is too low":** the whole BvP edge is +2.2 over taking any hot
  bat (CIs overlapping, 376 decided) and swings 60.4% → 69.1% across the two
  halves of the season. Raising the floor doesn't rescue it — no floor beats
  `bvp_only+veto` while staying above ~2 picks/day. The open question is now
  whether BvP should survive at all, which wants a third season of boards
  rather than a threshold tweak.
- **Why is the middle of the H/9 range flat?** Hot bats face starters at
  6.5–11.0 H/9 with essentially no variation in outcome (59.8–63.7 across three
  bins, non-monotone), then jump at 11+. Still unexplained. The obvious
  confound — blowouts handing the lineup extra plate appearances — has been
  checked and **ruled out** (see below), so something else is going on. Worth
  knowing before leaning harder on the rule.
- **No odds attached.** Hit rate is not ROI. A 65% hit rate at -160 is roughly
  break-even. Attaching prices to picks is already on the roadmap in IDEA.md
  and would change which of these variants actually wins. Run 1 sharpens this:
  the baseline's 64.9% is within noise of break-even, so the screen may not
  currently be profitable at all.

## Pitcher and bullpen walk rates do not help a hit prop (Sept 2026)

Walks are the second half of the at-bat story — at four plate appearances, no
walks records a hit 65.9% of the time, one walk 53.4%, two 36.6% — so the
obvious next feature is the opposing staff's tendency to issue them. The
batter's own walk rate had already failed (AUC 0.506 against the hit), so the
hypothesis was that the *pitchers* carry the predictable part.

**Setup.** 7,137 batter-games over 30 slates. Opposing starter walk rate is
season-to-date from the MLB API (206 starters, spread 0.041-0.177 per batter
faced); bullpen rate is the team's relievers across the window (30 teams,
0.082-0.141). A first pass using trailing rates built inside the 30-slate
window was underpowered — roughly four to six starts per pitcher — and is not
the basis for the conclusion below; the season-long rates are.

**The mechanism is real.** Walks rise cleanly and monotonically with the
opposing staff's rate:

    quartile   walks     PA      AB     P(hit)
    Q1         0.310    3.99    3.64    61.2%
    Q2         0.383    3.99    3.56    59.5%
    Q3         0.434    4.00    3.51    61.3%
    Q4         0.481    4.08    3.56    61.0%

Q1 to Q4 is +0.171 walks per batter-game, a 55% increase. The feature is
measuring what it claims to measure.

**It does not reach the outcome, and the table says why.** A wild staff hands
out more walks *and* more trips to the plate — more baserunners, longer
innings, the lineup turning over further. PA goes +0.090 while walks go +0.171,
so at-bats move only -0.086 and hit probability moves -0.2 points. The two
effects very nearly cancel.

    AUC predicting 'got a hit'
      starter season BB rate    0.504
      bullpen season BB rate    0.484
      lineup slot alone         0.562

Adding it to slot made things worse in the trailing-rate pass (0.572 -> 0.564),
which is what an uninformative feature does to a fitted combination.

**Conclusion: not worth adding.** This is not a power problem — the walk effect
is clearly detected at n=7,137, it simply does not propagate to at-bats. Note
what that implies for the walk mechanism generally: the reason walks hurt a hit
prop is that a *particular batter* gets pitched around on a *particular day*,
which is a batter-and-situation effect, not a staff-level trait. Staff-level
walk rates cannot see it. If the overconfident top end above model_p 0.72 is a
walk effect, this is not the way to capture it.

## Refitting with projected at-bats: no gain, because recent_ab already had it

Lineup slot predicts the hit on its own (AUC 0.545 over 5,934 starter-games),
and at-bats drive the outcome (AB=2 hits 36.1%, AB=4 68.9%), so the obvious
move was to project at-bats from the assumed slot and refit `pricing._COEF`.

**Setup.** 30,783 decided board rows over 129 days (2026-04-01 to 2026-08-09),
split by date — first half fits, second half tests, as `calibrate_model.py`
already does. `proj_ab` is built the way the board would have to build it: the
slot assumed from the batter's **prior** starts, never the one he took that
day. 1,856 boxscores were pulled to reconstruct the history; 99.5% of rows got
a prior slot.

**Result: nothing.**

    feature set                       AUC     log-loss
    shipped 4                       0.5756    0.66033
    4 + proj_ab                     0.5769    0.65985
    proj_ab REPLACING recent_ab     0.5754    0.66029
    proj_ab alone                   0.5499    0.66558
    recent_ab alone                 0.5441    0.66662

AUC delta from adding it: **+0.0013, bootstrap 95% CI [-0.0027, +0.0052]**.
Straddles zero.

**Why, and it is the interesting part.** `proj_ab` and `recent_ab` correlate at
**+0.410**. Both are measuring "this man is a regular who bats near the top",
one through his lineup slot and one through how many at-bats he has taken
lately. `proj_ab` is the better single feature — alone it beats `recent_ab`
alone, 0.5499 to 0.5441 — but swapping one for the other is a wash and running
both buys 0.0013. The comment on `recent_ab` in this script always said "a
regular, not a bench bat; **also more PA today**"; that parenthetical turns out
to be carrying most of the lineup signal already.

**Not shipped.** A change with no measurable gain is not worth a new live data
dependency: the board would have to pull and maintain boxscore lineup history
before every card, which is a fetch that can fail or go stale on exactly the
days it matters. `sharp_edge.lineup` and `calibrate_model.py --slots` are kept,
because the slot numbers are worth having and the harness should exist for the
next attempt.

**What this does not settle.** The live overconfidence above model_p 0.72 —
0.775-0.800 predicting 81.1% and delivering 56.2% — was measured on picks in
Aug/Sept, and this backtest is April-August with only 29-68 held-out rows above
0.72. It cannot confirm or rule out that projecting at-bats would fix the top
end; there is simply not enough of a top end in this sample to look at. Testing
that needs the live pick record to grow, not another backtest on this window.

## Bullpen quality and the posted lineup slot: neither ships (Dec 2026)

Two versions were still untested after September: how *hittable* a bullpen is
(only its walk rate had been tried), and the slot a batter **actually** hits in
rather than the one guessed from his last three starts.

**Setup.** The same 30,783 decided rows, split by date and fitted both ways
round. All 2,429 box scores of 2026 supplied the slots and each team's reliever
totals up to the day before, shrunk toward the league. Intervals are bootstraps
over days. "Shipped" is a refit of the live features on each half.

                               test 2nd half         test 1st half
    added to shipped           AUC delta             AUC delta
    bullpen BAA                -0.0003               -0.0018
    bullpen K rate             -0.0001               -0.0008
    bullpen BAA, last 14 days  -0.0000               -0.0002
    BAA x innings it covers    +0.0001               +0.0001
    home / away                -0.0008               -0.0003
    guessed slot               +0.0020 [-.002,+.005]  +0.0039 [+.001,+.007]
    ACTUAL slot                +0.0036 [+.000,+.007]  +0.0037 [+.000,+.007]

**Bullpen: nothing.** On its own it scores AUC 0.508.

**Actual slot: a real gain that does not reach the card.** The two legs that get
bet went 75.0% -> 75.8% in one half and 73.8% -> 72.2% in the other. It is also
not reliably better than the guess, which matched the real slot 59.5% of the time.

**The price already has it by the time the lineup is out.** 10,563 priced
starters, 2026-08-10 on, after the training window. Coefficient on projected
at-bats from the actual slot, fitted alongside FanDuel's price:

    price captured        n       slot beyond price
    6h+ before          8,118     +0.151 [+0.002, +0.307]
    2-6h before         7,851     +0.120 [-0.038, +0.294]
    under 2h            6,478     +0.079 [-0.088, +0.255]

Batters moved up three or more spots are the tempting case: 65% hits, and at
early prices +2.4% ROI [-8.6, +10.9] on 335. That is not distinguishable from
zero, and nobody could have known the move at that price. Under two hours out it
is -2.7% [-13.8, +7.4] on 261.

**The top end looks fine now.** Live picks from 2026-08-10 on, rescored with the
current model: 0.70 and above says 71.6% and hit 73.5% (n=98). The regression in
`VS_HAND_REGRESSION_PA` was motivated by some of these picks, so this is a check
rather than a clean test, but there is no overconfidence left here to explain.

**Conclusion.** Don't build a live lineup feed for the model's sake. The one use
left for it is avoiding men who aren't playing: 68 of 482 live picks since
2026-08-10 were void.

## Closing line value on the card: about zero (Dec 2026)

Do the card's prices beat FanDuel's last price before first pitch? Wins and
losses take a season to answer whether picks are good; this takes weeks.

**Setup.** 33 cards, 2026-08-21 to 2026-09-25, 91 legs. The close is the last
archived price before first pitch and after the card was made, which exists for
78 legs, at a median 104 minutes out. Positive means the price got shorter.

    all legs                    78     +0.07 pts  [-0.23, +0.37]
    close within 2h             43     -0.03 pts  [-0.52, +0.45]
    close within 1h             26     +0.35 pts  [-0.23, +0.89]
    whole board, same window 4,566     -0.30 pts

37% got shorter, 28% didn't move, 35% got longer. The card does a shade better
than the board as a whole and nowhere near enough: FanDuel's margin on this
market is about four points (priced starters hit 60.9% against 65.1% implied), so
a leg has to beat the close by roughly that much to be worth betting. Only the
"yes" side is posted, so the margin can't be taken out of either price.

The results agree so far: 10-22 on the cards, -6.5% ROI, and 57.8% of legs hit
against 67.0% implied. All but three cards came from the model before the
2026-09-22 refit, so this mostly judges the old one. The current model has 8 legs.

**The archive mixes days.** About 7% of its rows are the *next* day's game, caught
by an evening pass once a batter's own game had started. `mlb_close.pre_game`
drops them; do the same in any analysis that takes a "latest" price.

## Recent vs-hand splits: real signal, far too weak to act on (Sept 2026)

The board picks the same names constantly — Bateman on 12 of 26 cards, Chandler
Simpson on 65% of boards. The reason is structural rather than stale data: a
variance decomposition of the shipped model puts **76% of the score on
`vs_hand_avg`** and 87% on batter terms against 13% on the pitcher, and
`vs_hand_avg` is a CAREER split that barely moves. Arraez's ran .329 to .332
across fifteen days (sd 0.0009) on 3,044 career plate appearances. The data is
fresh — PA counts climb daily — the model simply does not respond to the day.

So: replace the career split with recent form against the same hand, on the
theory that a career .300 hitter in a .100 week is not a good pick today.

**Built** from the backtest boards themselves, which record batter, date,
opposing hand, hits and PA — a near complete daily log (34,787 player-games,
624 batters, 129 dates). Coverage is better than expected: 91% of rows have a
7-day vs-hand sample (median 12 PA), 96% have 30-day (median 41 PA).

**The signal is real and it is small.** Unlike the overall 7-day average, which
is non-monotone and therefore noise, the hand-specific version orders correctly:

    7d vs this hand    ice<.150  59.9% | cold 61.1% | ok 61.2% | warm 61.7% | hot>.400 62.7%
    30d vs this hand   ice<.150  57.9% | cold 60.8% | ok 62.6% | warm 62.6% | hot>.400 60.2%
    CAREER vs hand     .150-.225 53.0% |            ok 62.2% |            warm-.400 72.0%

The career split spreads **19 points**; the 7-day split spreads **2.8**. Making
it hand-specific was the right instinct — it fixed the monotonicity the generic
hot-bat gate never had — and it is still roughly a seventh of the strength.

**It adds nothing to the model.**

    shipped 4                          AUC 0.5756   log-loss 0.66032
    + 7d vs-hand (shrunk)              AUC 0.5746   log-loss 0.66047
    + 30d vs-hand (shrunk)             AUC 0.5753   log-loss 0.66035
    + both                             AUC 0.5746   log-loss 0.66046
    recent splits INSTEAD of career    AUC 0.5476   log-loss 0.66599

**And as a slump FILTER it actively hurts, monotonically with strictness.**
Scoring the top two of each board across 129 days:

    no filter (ships today)      201/258 = 77.9%
    drop 7d vs-hand < .150       200/258 = 77.5%
    drop 7d vs-hand < .200       199/258 = 77.1%
    drop 7d vs-hand < .225       193/258 = 74.8%
    drop 30d vs-hand < .200      196/258 = 76.0%
    drop 30d vs-hand < .225      194/258 = 75.2%
    drop 7d<.200 AND 30d<.225    190/258 = 73.6%

p = 0.304, so no single filter is significantly worse — but there is no
threshold that helps, and the damage rises with the bar. The mechanism is
plain: excluding a good hitter for a cold fortnight does not promote a better
bet, it promotes a worse hitter. The slump costs less than the replacement.

**Not shipped.** Worth noting what this says about "hot batters against cold
pitchers": the pitcher half is already only 13% of the score and its strongest
term correlates +0.011 with a hit, and the batter half is better served by the
career number than the recent one. The screen was built that way once and
retired for measuring worse over 129 days; this is the third route back to it
that the data has turned down.

## The live board broke the model, and the backtest could not have said so (Sept 2026)

Prompted by a flat refusal to keep betting the card: 9-19 over 28 settled
parlays, and the suspicion that the screen had been better before prices and
EV arrived. The screen had not. Something else had.

### The card record, first, because it is smaller than it looks

28 settled cards, flat 1u: **-1.44u, -5.1% ROI**. Winners averaged +82 and
losers +285. Against the model's own forecast (12.67 expected sweeps) the
9 actual sits at P(<=9) = 0.11 — the bottom edge of the 80% band, not outside
it. Most of what makes 9-19 *feel* catastrophic is that a 2.43-leg parlay at
the screen's unchanged 66.5% leg rate sweeps 0.665^2.43 ~ 39%, or 11.0 of 28.
The bet got structurally harder; the picks did not get worse.

They demonstrably did not get worse. The rules swapped on 2026-08-18; live
picks either side hit 65.6% (24 days, old rules) and 66.8% (32 days, new),
Fisher p = 0.90. The `batter_simple` shadow's top-2 swept 65.4% against the
board's 50.0%, which reads badly until it is paired: 6 discordant days to 2,
McNemar p = 0.29.

### What was actually wrong

`model_p` was overconfident live and had no ranking power at all — **AUC 0.490
over 275 graded legs, correlating -0.049 with getting a hit**. Claimed 71.9%,
delivered 66.2% (z = -2.12), and worse the higher it went: above 0.75 it
claimed 79.0% and delivered 55.6%.

The entire error sits on one population.

| `vs_hand_pa` | n | model says | actual | gap | z |
|---|---|---|---|---|---|
| under 400 | 115 | 73.6% | 58.3% | **-15.3** | -3.75 |
| 400+ | 160 | 70.7% | 71.9% | +1.2 | +0.33 |

On a thick split the model was already honest. Holds in both date halves
(-19.9 / -12.3 thin, +4.8 / -2.1 thick), and it is a plateau rather than an
edge — gaps of -0.4, -0.3, +1.2, -0.2, +0.2 for gates of 200 through 600 PA.

### Why 129 days of backtest could not see it

Median `vs_hand_pa` at the betting bar: **backtest 837, live 81.** Historical
boards are built from box scores, so every row is a man who was in the lineup;
the live board is the active roster, call-ups included. 57% of live bet rows
have under 100 PA behind their career split against 25% in the backtest.

This is the same observation that `33ab4cd` wrote down — *"the population that
produces this cannot appear in the sample the model was fitted and checked
on"* — and then `418309a` reverted `MIN_VS_HAND_PA` because it cost 0.0012 AUC
**on the backtest**. The instinct was right and the test set could not answer
it. 20 PA was also far too low a threshold: the damage runs out to ~400.

### The fix: regression, not a gate

`vs_hand_avg` is now regressed toward league mean by its own sample size,
k = 395 PA, derived from the spread of talent among the 293 batters with 800+
PA against a hand (observed sd .0245, sampling sd .0110, true-talent sd .0218;
k = p(1-p)/sd_true^2). **No outcome is used to fit it.** That it lands inside
the 200-400 plateau the live results show is a check on the constant, not its
source. The model was refit on the regressed column — the coefficient rises
5.96 -> 7.07, answering the lost spread — and `MIN_MODEL_P` moved 0.72 -> 0.70
onto the compressed scale.

Live, on 275 legs the refit never saw:

| | all legs | thin (<400 PA) | thick (400+) |
|---|---|---|---|
| before | -5.7 (z -2.12) | -15.3 | +1.2 |
| after | **-1.6** (z -0.56) | -6.4 | +1.9 |

and ranking power goes from **AUC 0.490 to 0.586**, correlation -0.049 to
+0.146. On 2026-09-18 the old top two were Spencer Jones (51 PA, quoted 84.3%)
and Brett Bateman (100 PA, 76.7%); both lost. The new top two are Keaschall
(535 PA) and Chourio (482 PA); both won.

### What it cost, and what is not yet known

Held-out backtest AUC falls 0.5767 -> 0.5668. That is the trade being made
deliberately: the loss is measured on a population that structurally excludes
the failure, the gain on the population that gets bet.

The bar at 0.70 is **provisional**. Scored over 35 live days at archived
prices the card reads 4.5 legs/-37% at 0.66, 3.8/-18% at 0.68, 2.6/+3% at
0.70, 2.0/-10% at 0.72 — but that is 35 days at ~60% price coverage and
nothing should be built on it. The structural half of the argument is better:
at 0.72 and above the two-leg floor carries every card, so 0.70 is simply the
last bar that can admit a third leg.

Leg count was deliberately **not** capped. Sweep multiplies, so a leg at 71%
costs 29% of the ticket and has to be priced better than 71% to earn its
place; that is a price test, not a confidence test, and `model_p * decimal > 1`
is the exact form of it. It was removed as a selection rule for good reason
when the probability feeding it was 15 points wrong on 42% of admitted legs.
With an honest probability it is worth revisiting — once there is enough
matched price history to measure it rather than estimate it.

Finally, hold the AUC 0.586 loosely. The coefficients are out of sample and
the constant is unfitted, but the decision to regress at all was taken because
of these 275 legs. A further month of graded live picks settles it.

### The track record is frozen per model, not rewritten (Sept 2026)

Recording the refit exposed a hole in the pick history that the refit itself
would have walked straight into. What the table must answer is "what did we
suggest that day", and that has exactly one answer per day: the model in
force when the card was published.

Three write paths could reach a recorded day, and two of them were unsafe
once the model changed under them:

  * `start_catchup` — safe. Plans only days with no `screen_runs` row, so a
    restart re-runs nothing.
  * the intra-day re-screen (`regenerate_today`, `replace=True`) — **unsafe**.
    It clears the day's unresolved picks and writes the current board. On
    2026-09-21 that was seven live picks made under the old model and a
    pending card; the next refresh would have replaced them with what the new
    model would have said, and the record would have claimed a suggestion that
    was never made.
  * a manual backfill over a past range — **unsafe, and worse**, because it
    does not overwrite. `insert_picks` is `ON CONFLICT DO NOTHING`, so the new
    model's *different* batters are added beside the old ones and the day
    silently becomes a blend of two models with nothing to tell them apart.

Settled rows were never at risk — `delete_picks` defaults to
`unresolved_only=True` — so this only ever threatened today and any pending
day, which is precisely the window where a suggestion still matters.

Every pick now carries `metrics.model_version`, a hash of the coefficients,
medians, feature list and regression constants, so it cannot be forgotten when
a number changes. Any write to a (screen, date) already recorded under a
different version is refused and logged, and `regenerate_today` reports
`frozen` rather than a silent zero. Picks written before the stamp existed
read as `legacy` and freeze too, which is right: they are exactly the rows
whose model can no longer be identified.

Changing the model therefore freezes every day that preceded it. That is the
intended behaviour, not a limitation — the shadow screen and the live record
are only worth anything if they say what was actually on the card that day.
