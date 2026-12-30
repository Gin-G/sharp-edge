# AGENTS.md

Sharp Edge: sports betting analytics. Syncs bet history from the books (FanDuel; DraftKings in progress), runs daily MLB batter-hit and home-run screens, a daily NBA prop board and a weekly NFL one, tracks every pick to a settled outcome, and exposes it all to Claude via an in-app chat and an MCP server.

Project status, goals and the open to-do list live in [IDEA.md](IDEA.md). The IdeaBRD tracker app reads and writes that file, so keep its YAML frontmatter (`status`, `progress`) and the `## Todos` checkbox list format intact when you edit it, and tick or add to-dos there when your change completes or creates one.

## Stack

- Backend: Python 3.12 (package requires >=3.10), FastAPI, `mcp`, httpx, pydantic-settings, `anthropic`; SQLite (aiosqlite) in dev, Postgres (asyncpg) in prod behind one `BetDatabase` interface. Models: pybaseball/Statcast, MLB-StatsAPI, nfl_data_py, pandas. Playwright + headed Chromium under Xvfb for DraftKings.
- Frontend: SvelteKit (static adapter) + Tailwind + TypeScript, served by nginx.
- Infra: Helm chart on K3s, CNPG Postgres, ExternalSecrets from OpenBao, Traefik ingress with an `/api` strip middleware, cert-manager. Images `<DOCKER_USER>/sharp-edge-{backend,frontend}`.

## Layout

```
backend/src/sharp_edge/
  api.py            FastAPI app (entry point `sharp-edge-api`)
  server.py         MCP stdio server (entry point `sharp-edge-mcp`)
  chat.py           /chat: Anthropic tool use over the same core functions
  batters.py, homers.py, lineup.py   MLB screens
  nfl/              NFL prop board: projections (from NFL-API), screen, gamemodel/gamesim, altparlay, tracking
  nba/              NBA prop board: data (ESPN), odds (FanDuel), model, screen, tracking, backtest
  mlb_close.py      Closing prices for the MLB card, read back from data/odds/ on GitHub
  shop.py           FanDuel vs DraftKings game lines: best price, arbitrage, middles
  fanduel/, draftkings/, oddsapi/    Book clients (FanDuel auth/odds; DK via browser; The Odds API aggregator)
  books.py, pricing.py, bundle.py, tracking.py, analysis.py
  db/               base.py interface + sqlite.py / postgres.py
  config.py         Settings (env-driven)
backend/tests/      pytest suite
backend/scripts/    Research/ops scripts: backtest_batters.py, snapshot_odds.py, calibrate_*.py, season_audit.py, role_lotto/, rung_study/
data/odds/          Daily FanDuel odds snapshots (parquet), committed by CI
frontend/src/       routes/ (mlb, nfl, nba, calendar, chat, settings, ...), lib/ (api.ts, cache.ts, components/)
helm/sharp-edge/    Chart: backend (+ pybaseball cache PVC), frontend, CNPG, ExternalSecret, ingress/middleware, NFL refresh/settle CronJobs, post-deploy smoke Job
test.py, test_hr.py CLIs that print the batter / HR screens (not tests)
```

## Setup

```bash
cd backend
pip install -r requirements.txt && pip install --no-deps -e .   # what CI does; requirements.txt = core + model deps
pip install -e '.[dev]'                                          # alternative: pytest, pytest-asyncio, ruff
cp ../.env.example ../.env
```

Env (see `.env.example` and `backend/src/sharp_edge/config.py`): `DATABASE_URL` (default SQLite at `~/.sharp-edge/bets.db`), `FANDUEL_EMAIL/PASSWORD/STATE`, `FANDUEL_BASIC_AUTH`, `DRAFTKINGS_STATE`, `DRAFTKINGS_HEADLESS`, `ODDS_API_KEY`, `ODDS_API_BOOKS`, `ANTHROPIC_API_KEY`, `SESSION_SECRET`, `SHARP_EDGE_GOOGLE_CLIENT_ID/SECRET`, `GOOGLE_REDIRECT_URI`, `FRONTEND_URL`, `OWNER_EMAIL`, `OWNER_LEGACY_UIDS`, `HOST`, `PORT`, `LOG_LEVEL`, `CORS_ORIGINS`.

## Build

- `docker build backend` (Chromium + Xvfb layer adds ~400MB; see DRAFTKINGS.md for a FanDuel-only build).
- `docker build --build-arg VITE_API_BASE=<api url> frontend`. Frontend bundle: `cd frontend && npm run build`.

## Test

```bash
pytest backend/tests -v          # CI needs pytest-asyncio installed; async smoke tests fail without it
cd frontend && npm run check     # svelte-check (not run in CI)
```

Ruff is configured in `pyproject.toml` (line length 100, target py311) but CI does not run it. There are no frontend unit tests.

## Run locally

- `docker compose up`: backend on :8000 (SQLite at `/data/bets.db`, mounted from `~/.sharp-edge` so the native MCP server shares the DB; `backend/src` mounted for reload), frontend on :5173. Uses `.env` if present. A commented-out Postgres service mirrors prod.
- Without Docker: `sharp-edge-api`, or `sharp-edge-mcp` for Claude Desktop/Code (config snippet in README).
- MLB screens from the CLI: `python test.py`, `python test_hr.py [--stub]` (full runs scrape three Statcast seasons; minutes).
- MLB data sources (statsapi.mlb.com, baseballsavant, baseball-reference) need open network.

## Deploy

- Push to `main` touching `backend/**`, `frontend/**` or `build.yml` runs `.github/workflows/build.yml`: pytest, then build/push both images tagged with the 7-char SHA (frontend built with the production `VITE_API_BASE`), then `yq` writes `.backend.image.tag` / `.frontend.image.tag` in `helm/sharp-edge/values.yaml` (fetch, reset, write, push, 3 retries). Secrets: `DOCKER_USER`, `DOCKER_PW`.
- ArgoCD rolls the chart out; the Application manifest is not in this repo (README: "Deploy via ArgoCD or helm install").
- After each sync ArgoCD runs `templates/smoke-job.yaml` in the cluster, probing the API through Traefik (`/health`, screen status, `/picks/track-record`). A failure marks the sync failed but does not roll back or fail anything in GitHub; read it with `kubectl logs -n sharp-edge job/sharp-edge-smoke`. It does not cover Cloudflare or the tunnel.
- Scheduled/manual research jobs: `snapshot-odds.yml` (6 passes a day in MLB season, commits to `data/odds/`), `backtest-batters.yml` (manual; build/eval/sweep, results in job summary). In-cluster CronJobs: NFL refresh every 4h plus just before kickoffs, NFL settle 13:00 UTC, NBA refresh every 30 min from 16:00 to 03:30 UTC, NBA settle 09:00 UTC, bet sync 12:30 UTC.

## Conventions

- One `BetDatabase` interface; implement new queries in both `db/sqlite.py` and `db/postgres.py`. Every user-owned query carries the session `uid` from `get_uid`: `google:<sub>` for a signed-in account, or an anonymous per-browser id when Google sign-in isn't configured. The pick boards are public and take no uid. A route that rewrites the shared pick record depends on `require_maintenance` (the owner, or the in-cluster cronjobs).
- Chat Anthropic keys are supplied per request by each visitor; no server-side key in the chart.
- Screen thresholds are backed by measurement: hypotheses, variants and results are recorded in EXPERIMENTS.md / EXPERIMENTS_NFL.md. Rerun the backtest and record results there before changing defaults.
- `data/odds/` is written by CI; don't hand-edit or delete snapshots (odds are not retrievable after the fact).

## Gotchas

- `SESSION_SECRET` must be set in prod; the default in `config.py` is public, and the app refuses to start Google sign-in on top of it. The chart requires it from `sharp-edge-secrets`, so removing that key from OpenBao takes the pod down on its next restart.
- Keep `DRAFTKINGS_HEADLESS=false`; Akamai blocks headless Chromium. Don't switch the Dockerfile CMD to `xvfb-run` (hangs as PID 1).
- Backend needs ~4Gi for a cold Statcast scrape; the pybaseball cache PVC avoids repeating it.
- NFL projections regress to the mean and lines don't, so raw "projection minus line" gaps are mostly artefact; see EXPERIMENTS_NFL.md before touching the NFL screen.
- nflverse numbers the playoffs as weeks 19 to 22. A playoff board is too small to fit its own market correction and uses `model.PLAYOFF_FITS`, measured on 2026; remeasure before the 2027 playoffs.
- NBA.com's stats API timed out or refused every request from the dev machine; NBA data is ESPN's public API. FanDuel's NBA page also lists simulated games, which `nba/odds.py` drops by exact club name.
- NBA picks are unproven against prices; read EXPERIMENTS_NBA.md before changing the pick rule.
- The Odds API key is on the free plan: 500 credits a month, one per market per game for up to ten books. `oddsapi/picks.py` prices only the games we have picks in (for MLB, the day's card), and only when the owner asks. Never put a paid fetch behind a page load or a cronjob without doing that sum.
- `snapshot-odds.yml` and the build bump both push to `main`; pull before pushing.

## Other docs

- [README.md](README.md): architecture, API endpoints, MCP tools, NFL props notes
- [EXPERIMENTS.md](EXPERIMENTS.md): batter screen hypotheses, backtest how-to and results
- [EXPERIMENTS_NFL.md](EXPERIMENTS_NFL.md): NFL board measurement
- [EXPERIMENTS_NBA.md](EXPERIMENTS_NBA.md): NBA projection test, pick rule, what is unproven
- [DRAFTKINGS.md](DRAFTKINGS.md): why DraftKings runs in a real browser, ops notes, limits
- [claude_prompt_80626.md](claude_prompt_80626.md): an older hand-off prompt for running the batter backtest
