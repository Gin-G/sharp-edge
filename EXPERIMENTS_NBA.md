# Experiments: NBA props

What was measured before the NBA board shipped (December 2026), and what wasn't.
Reproduce with `python -m sharp_edge.nba.backtest` (about a minute for the first
download of two seasons, seconds with `--no-update`).

## The open question

**Nobody has shown these picks beat FanDuel.** Prop prices can't be fetched after
the fact and no archive existed, so the model could only be tested against
results, not against prices. Every line on the board is now stored with its first
and last price before tip-off (`nba_lines`), picked or not, and `/nba/record`
compares our error with FanDuel's on all of them. If FanDuel's number stays the
better forecast over a few thousand lines, the picks are noise.

## Data

NBA.com's stats API times out or refuses connections from here, so `nba_api` was
not an option. Box scores, schedule and injuries come from ESPN's public API, prices
from FanDuel's. 1,760 games, 38,210 player rows, 2025-10-21 to 2026-12-22.

## The projection

Expected minutes (recent games count more, half-life 4 games) times per-minute
rate (half-life 20 games), adjusted for the opponent and for the output of
teammates who are out. Settings and weights were chosen on 2025-26 only, then
tested once on 2026-10-29 to 12-22: 5,007 player-games with 18 or more projected
minutes. Average miss, lower is better:

| Stat | Model | Last 10 games | Season average |
|---|---|---|---|
| Points | 5.062 | 5.177 | 5.117 |
| Rebounds | 1.936 | 1.993 | 1.976 |
| Assists | 1.488 | 1.525 | 1.510 |
| Threes | 1.018 | 1.046 | 1.028 |
| Pts+Reb+Ast | 6.349 | 6.471 | 6.405 |

Better in all five, by 1 to 2% over a season average. That is a small gain.
Stated probabilities match what happened closely, slightly overconfident at the
low end. The test knows who actually sat out; live, the board knows only the
injury report, so expect live results to be a little worse.

## What was tried and dropped

- **The team's implied points from the game line.** It got a negative weight,
  because when a star sits his team's total drops while his teammates' numbers
  rise. With absences measured directly, it made last season's error worse.
- **Raw gaps against FanDuel.** Most were role changes FanDuel already knew about.
  A player's lines all sitting a third above our number means more minutes, not
  five good unders. The board now scales a player's projections to the role his
  lines imply together, and looks for the one stat out of step with the rest.

## The pick rule

Chosen by judgement, not by results, because there were no prices to test on:

- 8 to 15 points of probability over FanDuel's price with the margin removed.
  A 5-point floor gave 64 picks in one night. Above 15, assume we are missing news.
- Positive expected value at the posted price, between -200 and +200.
- Not on the injury report, one pick per player.
- The parlay is the two likeliest picks from different games.

Don't tune these on a few weeks of results. Change them only with the archive.
