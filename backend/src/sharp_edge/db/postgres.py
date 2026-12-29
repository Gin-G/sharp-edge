"""PostgreSQL backend — for production via CloudNativePG."""

import csv
import json
from datetime import datetime
from typing import Optional

import asyncpg

from .base import (
    NBA_LINE_COLUMNS, NBA_LINES_SCHEMA, NBA_WRITE_COLUMNS, nba_upsert_sql,
    NFL_LINE_COLUMNS, NFL_LINES_SCHEMA, nfl_lines_upsert_sql, _DUPLICATE_IMPORT,
   BetDatabase, NFL_ALT_PARLAY_COLUMNS, NFL_CARD_COLUMNS, NFL_PAPER_COLUMNS, NFL_PLACED_COLUMNS, NFL_GAME_ADDED_COLUMNS,
                   NFL_PICK_ADDED_COLUMNS,
                   NFL_PICK_COLUMNS,
                   NFL_SNAPSHOT_COLUMNS, PARLAY_COLUMNS, PICK_COLUMNS)


def _to_dt(v):
    """Coerce ISO-8601 strings to datetime; asyncpg refuses str for timestamptz.
    SQLite tolerated raw ISO strings; Postgres does not."""
    if v is None or isinstance(v, datetime):
        return v
    if isinstance(v, str):
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    raise TypeError(f"unsupported timestamp type: {type(v).__name__}")


def _until_dt(v):
    """A date-only `until` means through the end of that day. Coercing it
    straight to a datetime lands on 00:00 and drops the day entirely."""
    dt = _to_dt(v)
    if isinstance(v, str) and len(v) == 10:
        dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    return dt


def _nfl_row(row) -> dict:
    """Normalise an nfl_picks / nfl_cards row for JSON.

    Same job as ``_parlay_row``: timestamps to ISO, JSONB back to Python.
    """
    d = dict(row)
    for k in ("created_at", "resolved_at"):
        if d.get(k) is not None and not isinstance(d[k], str):
            d[k] = d[k].isoformat()
    for k in ("legs", "metrics"):
        if isinstance(d.get(k), str):
            d[k] = json.loads(d[k])
    return d


def _parlay_row(row) -> dict:
    """Normalise a model_parlays row for JSON: dates to ISO, legs to a list.

    ``legs`` is JSONB, which asyncpg hands back as a string unless a codec is
    registered, so it is decoded here rather than at every call site.
    """
    d = dict(row)
    for k in ("pick_date", "created_at", "resolved_at"):
        if d.get(k) is not None and not isinstance(d[k], str):
            d[k] = d[k].isoformat()
    if isinstance(d.get("legs"), str):
        d["legs"] = json.loads(d["legs"])
    return d


SCHEMA = """
CREATE TABLE IF NOT EXISTS bets (
    user_id TEXT NOT NULL,
    bet_id TEXT NOT NULL,
    sportsbook TEXT NOT NULL,
    bet_type TEXT NOT NULL,
    status TEXT NOT NULL,
    odds DOUBLE PRECISION,
    closing_line DOUBLE PRECISION,
    ev DOUBLE PRECISION,
    stake DOUBLE PRECISION NOT NULL,
    profit DOUBLE PRECISION DEFAULT 0.0,
    time_placed TIMESTAMPTZ,
    time_settled TIMESTAMPTZ,
    sport TEXT,
    league TEXT,
    bet_info TEXT,
    legs JSONB,
    leg_count INTEGER DEFAULT 1,
    tags TEXT,
    source TEXT DEFAULT 'fanduel',
    raw_json JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (user_id, bet_id)
);
CREATE TABLE IF NOT EXISTS bankroll_log (
    id SERIAL PRIMARY KEY,
    user_id TEXT NOT NULL,
    timestamp TIMESTAMPTZ DEFAULT NOW(),
    sportsbook TEXT, balance DOUBLE PRECISION,
    deposit DOUBLE PRECISION DEFAULT 0.0,
    withdrawal DOUBLE PRECISION DEFAULT 0.0, note TEXT
);
CREATE TABLE IF NOT EXISTS sync_state (
    user_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT,
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (user_id, key)
);
CREATE TABLE IF NOT EXISTS model_picks (
    screen TEXT NOT NULL,
    pick_date DATE NOT NULL,
    batter_id INTEGER NOT NULL,
    batter TEXT,
    team TEXT,
    pitcher_id INTEGER,
    opposing_pitcher TEXT,
    venue TEXT,
    score DOUBLE PRECISION,
    rank INTEGER,
    tags TEXT,
    metrics JSONB,
    source TEXT DEFAULT 'live',
    result TEXT,
    hr_actual INTEGER,
    hits_actual INTEGER,
    pa_actual INTEGER,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    resolved_at TIMESTAMPTZ,
    PRIMARY KEY (screen, pick_date, batter_id)
);
CREATE TABLE IF NOT EXISTS nfl_picks (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    player_key TEXT NOT NULL,
    market TEXT NOT NULL,
    player TEXT,
    player_id TEXT,
    position TEXT,
    team TEXT,
    event TEXT,
    kickoff TEXT,
    line DOUBLE PRECISION NOT NULL,
    side TEXT NOT NULL,
    fd_odds INTEGER,
    model_p DOUBLE PRECISION,
    edge_pts DOUBLE PRECISION,
    residual DOUBLE PRECISION,
    projection DOUBLE PRECISION,
    adjusted DOUBLE PRECISION,
    metrics JSONB,
    source TEXT DEFAULT 'live',
    result TEXT,
    actual DOUBLE PRECISION,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    resolved_at TIMESTAMPTZ,
    -- When this pick stops being revised: its own kickoff less card.LOCK_LEAD.
    -- Stored rather than derived so the deadline is answerable from the row and
    -- the -2h rule lives in exactly one place.
    lock_at TIMESTAMPTZ,
    -- The bet as first seen. Written on insert, absent from every DO UPDATE,
    -- so the opening number cannot be overwritten by a later board.
    open_line DOUBLE PRECISION,
    open_side TEXT,
    open_odds INTEGER,
    open_adjusted DOUBLE PRECISION,
    open_edge_pts DOUBLE PRECISION,
    open_result TEXT,
    PRIMARY KEY (season, week, player_key, market)
);
CREATE TABLE IF NOT EXISTS nfl_board_snapshots (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    market TEXT NOT NULL,
    taken_at TIMESTAMPTZ DEFAULT NOW(),
    rows INTEGER,
    signal_over INTEGER,
    signal_under INTEGER,
    suggested_over INTEGER,
    suggested_under INTEGER,
    residual_p10 DOUBLE PRECISION,
    residual_p50 DOUBLE PRECISION,
    residual_p90 DOUBLE PRECISION,
    fit_slope DOUBLE PRECISION,
    prob_offset DOUBLE PRECISION,
    PRIMARY KEY (season, week, market)
);
CREATE TABLE IF NOT EXISTS nfl_game_predictions (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    home_team TEXT NOT NULL,
    away_team TEXT NOT NULL,
    event TEXT,
    kickoff TEXT,
    exp_home_points DOUBLE PRECISION,
    exp_away_points DOUBLE PRECISION,
    exp_total DOUBLE PRECISION,
    exp_margin DOUBLE PRECISION,
    home_win_p DOUBLE PRECISION,
    market_spread DOUBLE PRECISION,
    market_total DOUBLE PRECISION,
    thin BOOLEAN,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    home_score INTEGER,
    away_score INTEGER,
    resolved_at TIMESTAMPTZ,
    PRIMARY KEY (season, week, home_team, away_team)
);

CREATE TABLE IF NOT EXISTS nfl_alt_parlays (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    kind TEXT NOT NULL,
    legs JSONB NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds DOUBLE PRECISION,
    model_p DOUBLE PRECISION,
    stake DOUBLE PRECISION NOT NULL,
    frozen BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    settled_decimal DOUBLE PRECISION,
    resolved_at TIMESTAMPTZ,
    PRIMARY KEY (season, week, kind)
);
CREATE TABLE IF NOT EXISTS nfl_alt_prices (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    player_key TEXT NOT NULL,
    market TEXT NOT NULL,
    line DOUBLE PRECISION NOT NULL,
    player TEXT,
    team TEXT,
    event TEXT,
    kickoff TEXT,
    open_odds INTEGER,
    odds INTEGER,
    model_p DOUBLE PRECISION,
    p_cal DOUBLE PRECISION,
    edge_pts DOUBLE PRECISION,
    hits4 INTEGER,
    first_seen TIMESTAMPTZ DEFAULT NOW(),
    last_seen TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (season, week, player_key, market, line)
);
CREATE TABLE IF NOT EXISTS nfl_paper_tickets (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    strategy TEXT NOT NULL,
    day TEXT NOT NULL,
    legs JSONB NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds DOUBLE PRECISION,
    model_p DOUBLE PRECISION,
    stake DOUBLE PRECISION NOT NULL,
    captured_at TIMESTAMPTZ DEFAULT NOW(),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    settled_decimal DOUBLE PRECISION,
    resolved_at TIMESTAMPTZ,
    PRIMARY KEY (season, week, strategy, day)
);
CREATE TABLE IF NOT EXISTS nfl_placed_bets (
    id SERIAL PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT '',
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    label TEXT,
    source TEXT,
    legs JSONB NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds DOUBLE PRECISION,
    model_p DOUBLE PRECISION,
    stake DOUBLE PRECISION NOT NULL,
    placed_at TIMESTAMPTZ DEFAULT NOW(),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    settled_decimal DOUBLE PRECISION,
    resolved_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS nfl_cards (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    legs JSONB NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds DOUBLE PRECISION,
    model_p DOUBLE PRECISION,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    resolved_at TIMESTAMPTZ,
    PRIMARY KEY (season, week)
);
CREATE TABLE IF NOT EXISTS screen_runs (
    screen TEXT NOT NULL,
    pick_date DATE NOT NULL,
    picks INTEGER NOT NULL DEFAULT 0,
    ran_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (screen, pick_date)
);
CREATE TABLE IF NOT EXISTS model_parlays (
    pick_date DATE PRIMARY KEY,
    legs JSONB NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds DOUBLE PRECISION,
    model_p DOUBLE PRECISION,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    resolved_at TIMESTAMPTZ
);
"""

INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_nfl_picks_week ON nfl_picks(season, week)",
    "CREATE INDEX IF NOT EXISTS idx_nfl_picks_result ON nfl_picks(result)",
    "CREATE INDEX IF NOT EXISTS idx_bets_user_id ON bets(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_bets_status ON bets(status)",
    "CREATE INDEX IF NOT EXISTS idx_bets_league ON bets(league)",
    "CREATE INDEX IF NOT EXISTS idx_bets_sportsbook ON bets(sportsbook)",
    "CREATE INDEX IF NOT EXISTS idx_bets_time_placed ON bets(time_placed)",
    "CREATE INDEX IF NOT EXISTS idx_bets_bet_type ON bets(bet_type)",
    "CREATE INDEX IF NOT EXISTS idx_bankroll_user_id ON bankroll_log(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_bets_tags ON bets USING gin(to_tsvector('english', coalesce(tags, '')))",
    "CREATE INDEX IF NOT EXISTS idx_model_picks_screen_date ON model_picks(screen, pick_date)",
    "CREATE INDEX IF NOT EXISTS idx_model_picks_result ON model_picks(result)",
]


async def _has_user_id_column(conn: asyncpg.Connection, table: str) -> bool:
    row = await conn.fetchrow(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = $1 AND column_name = 'user_id'",
        table,
    )
    return row is not None


async def _table_exists(conn: asyncpg.Connection, table: str) -> bool:
    row = await conn.fetchrow(
        "SELECT 1 FROM information_schema.tables WHERE table_name = $1", table
    )
    return row is not None


class PostgresDatabase(BetDatabase):
    def __init__(self, url: str):
        self.url = url
        self._pool: Optional[asyncpg.Pool] = None

    async def connect(self) -> None:
        self._pool = await asyncpg.create_pool(self.url, min_size=2, max_size=10)
        async with self._pool.acquire() as conn:
            # One-shot wipe when the old (single-user) schema is detected.
            if await _table_exists(conn, "bets") and not await _has_user_id_column(
                conn, "bets"
            ):
                await conn.execute(
                    "DROP TABLE IF EXISTS bets CASCADE; "
                    "DROP TABLE IF EXISTS bankroll_log CASCADE; "
                    "DROP TABLE IF EXISTS sync_state CASCADE;"
                )
            await conn.execute(SCHEMA)
            await conn.execute(NBA_LINES_SCHEMA)
            await conn.execute(NFL_LINES_SCHEMA)
            # CREATE TABLE IF NOT EXISTS will not alter a table that already
            # exists, so a column added after the fact needs this too.
            for name, pg_type, _ in NFL_PICK_ADDED_COLUMNS:
                await conn.execute(
                    f"ALTER TABLE nfl_picks ADD COLUMN IF NOT EXISTS {name} {pg_type}"
                )
            for name, pg_type, _ in NFL_GAME_ADDED_COLUMNS:
                await conn.execute(
                    f"ALTER TABLE nfl_game_predictions ADD COLUMN IF NOT EXISTS {name} {pg_type}"
                )
            # '' marks a bet from before placed bets had an owner; it shows to
            # nobody until claim_legacy_data gives it one.
            await conn.execute(
                "ALTER TABLE nfl_placed_bets ADD COLUMN IF NOT EXISTS "
                "user_id TEXT NOT NULL DEFAULT ''"
            )
            for idx in INDEXES:
                try:
                    await conn.execute(idx)
                except Exception:
                    pass  # GIN index may fail on empty table, that's fine

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()

    async def upsert_bet(self, user_id: str, bet: dict) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO bets (
                    user_id, bet_id, sportsbook, bet_type, status, odds, closing_line, ev,
                    stake, profit, time_placed, time_settled, sport, league,
                    bet_info, legs, leg_count, tags, source, raw_json, updated_at
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,NOW())
                ON CONFLICT(user_id, bet_id) DO UPDATE SET
                    status=EXCLUDED.status, profit=EXCLUDED.profit,
                    time_settled=EXCLUDED.time_settled, closing_line=EXCLUDED.closing_line,
                    ev=EXCLUDED.ev, raw_json=EXCLUDED.raw_json, updated_at=NOW()
                """,
                user_id, bet["bet_id"], bet["sportsbook"], bet["bet_type"], bet["status"],
                bet.get("odds"), bet.get("closing_line"), bet.get("ev"),
                bet["stake"], bet.get("profit", 0),
                _to_dt(bet.get("time_placed")), _to_dt(bet.get("time_settled")),
                bet.get("sport"), bet.get("league"), bet.get("bet_info"),
                bet.get("legs"), bet.get("leg_count", 1),
                bet.get("tags"), bet.get("source", "fanduel"), bet.get("raw_json"),
            )

    async def upsert_bets(self, user_id: str, bets: list[dict]) -> int:
        for bet in bets:
            await self.upsert_bet(user_id, bet)
        return len(bets)

    async def query_bets(self, user_id: str, **kwargs) -> list[dict]:
        conditions, params = self._build_filters(**kwargs)
        all_conditions, all_params = self._renumber(user_id, conditions, params)
        where = f"WHERE {' AND '.join(all_conditions)}"
        limit = kwargs.get("limit", 500)
        offset = kwargs.get("offset", 0)
        n = len(all_params)
        query = f"SELECT * FROM bets {where} ORDER BY time_placed DESC LIMIT ${n+1} OFFSET ${n+2}"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(query, *all_params, limit, offset)
            return [dict(r) for r in rows]

    async def get_summary_stats(self, user_id: str, **kwargs) -> dict:
        conditions = ["user_id = $1", "status IN ('SETTLED_WIN', 'SETTLED_LOSS')"]
        params = [user_id]
        idx = 2
        for key in ("league", "sportsbook", "bet_type"):
            if kwargs.get(key):
                conditions.append(f"{key} = ${idx}")
                params.append(kwargs[key])
                idx += 1
        if kwargs.get("since"):
            conditions.append(f"time_placed >= ${idx}")
            params.append(_to_dt(kwargs["since"]))
            idx += 1
        where = f"WHERE {' AND '.join(conditions)}"
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""SELECT COUNT(*) as total_bets,
                    SUM(CASE WHEN status='SETTLED_WIN' THEN 1 ELSE 0 END) as wins,
                    SUM(CASE WHEN status='SETTLED_LOSS' THEN 1 ELSE 0 END) as losses,
                    SUM(stake) as total_wagered, SUM(profit) as net_profit,
                    AVG(odds) as avg_odds, AVG(stake) as avg_stake,
                    MIN(time_placed) as first_bet, MAX(time_placed) as last_bet
                FROM bets {where}""",
                *params,
            )
            d = dict(row)
            wag = d.get("total_wagered") or 0
            d["roi_pct"] = round((d["net_profit"] / wag) * 100, 2) if wag > 0 else 0.0
            return d

    async def get_breakdown(
        self, user_id: str, group_by: str = "league", since: Optional[str] = None
    ) -> list[dict]:
        valid = {"league", "sportsbook", "bet_type", "sport"}
        if group_by not in valid:
            raise ValueError(f"group_by must be one of {valid}")
        conditions = ["user_id = $1", "status IN ('SETTLED_WIN', 'SETTLED_LOSS')"]
        params = [user_id]
        if since:
            conditions.append("time_placed >= $2")
            params.append(_to_dt(since))
        where = f"WHERE {' AND '.join(conditions)}"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""SELECT {group_by}, COUNT(*) as total_bets,
                    SUM(CASE WHEN status='SETTLED_WIN' THEN 1 ELSE 0 END) as wins,
                    SUM(stake) as total_wagered, SUM(profit) as net_profit
                FROM bets {where} GROUP BY {group_by} ORDER BY net_profit DESC""",
                *params,
            )
        results = []
        for row in rows:
            d = dict(row)
            d["losses"] = d["total_bets"] - d["wins"]
            d["win_pct"] = round(d["wins"] / d["total_bets"] * 100, 1) if d["total_bets"] else 0
            d["roi_pct"] = round(d["net_profit"] / d["total_wagered"] * 100, 2) if d["total_wagered"] else 0
            results.append(d)
        return results

    async def get_calendar_data(
        self, user_id: str, since: Optional[str] = None, until: Optional[str] = None,
        by_book: bool = False,
    ) -> list[dict]:
        conditions = ["user_id = $1", "status IN ('SETTLED_WIN', 'SETTLED_LOSS')"]
        params = [user_id]
        idx = 2
        if since:
            conditions.append(f"time_placed >= ${idx}")
            params.append(_to_dt(since))
            idx += 1
        if until:
            conditions.append(f"time_placed <= ${idx}")
            params.append(_until_dt(until))
            idx += 1
        book = ", sportsbook" if by_book else ""
        where = f"WHERE {' AND '.join(conditions)}"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""SELECT date(time_placed) as day{book}, COUNT(*) as total_bets,
                    SUM(CASE WHEN status='SETTLED_WIN' THEN 1 ELSE 0 END) as wins,
                    SUM(stake) as wagered, SUM(profit) as net_profit
                FROM bets {where} GROUP BY date(time_placed){book} ORDER BY day{book}""",
                *params,
            )
        return [dict(r) for r in rows]

    async def get_sync_state(self, user_id: str, key: str) -> Optional[str]:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT value FROM sync_state WHERE user_id = $1 AND key = $2",
                user_id, key,
            )
            return row["value"] if row else None

    async def set_sync_state(self, user_id: str, key: str, value: str) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO sync_state (user_id, key, value, updated_at) "
                "VALUES ($1, $2, $3, NOW()) "
                "ON CONFLICT(user_id, key) DO UPDATE SET "
                "value=EXCLUDED.value, updated_at=NOW()",
                user_id, key, value,
            )

    async def import_pikkit_csv(self, user_id: str, csv_path: str) -> int:
        count = 0
        with open(csv_path, "r") as f:
            for row in csv.DictReader(f):
                if row.get("status") not in ("SETTLED_WIN", "SETTLED_LOSS", "PLACED"):
                    continue
                legs = row.get("bet_info", "").split("|")
                await self.upsert_bet(user_id, {
                    "bet_id": row["bet_id"],
                    "sportsbook": row.get("sportsbook", "unknown"),
                    "bet_type": row.get("type", "straight"),
                    "status": row["status"],
                    "odds": float(row["odds"]) if row.get("odds") else None,
                    "closing_line": float(row["closing_line"]) if row.get("closing_line") else None,
                    "ev": float(row["ev"]) if row.get("ev") else None,
                    "stake": float(row.get("amount", 0)),
                    "profit": float(row.get("profit", 0)),
                    "time_placed": row.get("time_placed_iso"),
                    "time_settled": row.get("time_settled_iso"),
                    "sport": row.get("sports"),
                    "league": row.get("leagues"),
                    "bet_info": row.get("bet_info"),
                    "legs": json.dumps(legs),
                    "leg_count": len(legs),
                    "tags": row.get("tags"),
                    "source": "pikkit",
                    "raw_json": None,
                })
                count += 1
        return count

    async def insert_picks(self, rows: list[dict]) -> int:
        from datetime import date as _date
        inserted = 0
        async with self._pool.acquire() as conn:
            for r in rows:
                status = await conn.execute(
                    """INSERT INTO model_picks (
                        screen, pick_date, batter_id, batter, team, pitcher_id,
                        opposing_pitcher, venue, score, rank, tags, metrics, source
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
                    ON CONFLICT (screen, pick_date, batter_id) DO NOTHING""",
                    r["screen"], _date.fromisoformat(r["pick_date"]), r["batter_id"],
                    r.get("batter"), r.get("team"), r.get("pitcher_id"),
                    r.get("opposing_pitcher"), r.get("venue"), r.get("score"),
                    r.get("rank"), r.get("tags"), r.get("metrics"),
                    r.get("source", "live"),
                )
                # asyncpg returns e.g. "INSERT 0 1"; 0 rows means conflict-skipped
                inserted += int(status.rsplit(" ", 1)[-1])
        return inserted

    async def list_sync_state(self, key: str) -> list[tuple[str, str]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT user_id, value FROM sync_state WHERE key = $1 AND value <> ''", key)
        return [(r["user_id"], r["value"]) for r in rows]

    async def drop_duplicate_imports(self, user_id: str) -> int:
        async with self._pool.acquire() as conn:
            tag = await conn.execute(_DUPLICATE_IMPORT.format(
                u="$1", gap="extract(epoch from (s.time_placed - bets.time_placed))"), user_id)
        return int(tag.rsplit(" ", 1)[-1])

    async def upsert_nfl_lines(self, rows: list[dict]) -> None:
        if not rows:
            return
        async with self._pool.acquire() as conn:
            await conn.executemany(
                nfl_lines_upsert_sql(lambda i: f"${i}"),
                [tuple(r.get(c) for c in NFL_LINE_COLUMNS) for r in rows])

    async def list_nfl_lines(self, season, week=None) -> list[dict]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {', '.join(NFL_LINE_COLUMNS)} FROM nfl_lines WHERE season = $1 "
                "AND ($2::int IS NULL OR week = $2) ORDER BY week, player_key", season, week)
        return [dict(r) for r in rows]

    # ---------------- NBA ----------------

    async def upsert_nba_lines(self, rows: list[dict], now: str) -> None:
        if not rows:
            return
        async with self._pool.acquire() as conn:
            await conn.executemany(
                nba_upsert_sql(lambda i: f"${i}"),
                [(*(r.get(c) for c in NBA_WRITE_COLUMNS), now) for r in rows])

    async def list_nba_lines(self, since=None, until=None, picks_only=False,
                             unsettled_only=False) -> list[dict]:
        where, args = ["TRUE"], []
        if since is not None:
            args.append(since); where.append(f"pick_date >= ${len(args)}")
        if until is not None:
            args.append(until); where.append(f"pick_date <= ${len(args)}")
        if picks_only:
            where.append("picked_at IS NOT NULL")
        if unsettled_only:
            where.append("settled_at IS NULL")
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {NBA_LINE_COLUMNS} FROM nba_lines WHERE {' AND '.join(where)} "
                "ORDER BY pick_date DESC, pick_edge DESC NULLS LAST", *args)
        return [dict(r) for r in rows]

    async def set_nba_card(self, pick_date: str, legs: list[tuple[str, str]]) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            if await conn.fetchval(
                    "SELECT 1 FROM nba_lines WHERE pick_date = $1 AND on_card = 1 LIMIT 1",
                    pick_date):
                return False
            await conn.executemany(
                "UPDATE nba_lines SET on_card = 1 "
                "WHERE pick_date = $1 AND player_key = $2 AND market = $3",
                [(pick_date, *leg) for leg in legs])
            return True

    async def settle_nba_lines(self, rows: list[dict], now: str) -> None:
        if not rows:
            return
        async with self._pool.acquire() as conn:
            await conn.executemany(
                "UPDATE nba_lines SET actual = $1, result = $2, settled_at = $3 "
                "WHERE pick_date = $4 AND player_key = $5 AND market = $6",
                [(r["actual"], r["result"], now, r["pick_date"], r["player_key"],
                  r["market"]) for r in rows])

    # ---------------- NFL ----------------

    async def upsert_nfl_picks(self, rows: list[dict]) -> int:
        if not rows:
            return 0
        n = 0
        async with self._pool.acquire() as conn:
            for row in rows:
                status = await conn.execute(
                    """INSERT INTO nfl_picks (
                        season, week, player_key, market, player, player_id, position,
                        team, event, kickoff, line, side, fd_odds, model_p, edge_pts,
                        residual, projection, adjusted, metrics, source, lock_at,
                        open_line, open_side, open_odds, open_adjusted, open_edge_pts
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,
                              $16,$17,$18,$19,$20,$21,
                              $11,$12,$13,$18,$15)
                    ON CONFLICT (season, week, player_key, market) DO UPDATE SET
                        player=EXCLUDED.player, position=EXCLUDED.position,
                        team=EXCLUDED.team, event=EXCLUDED.event,
                        kickoff=EXCLUDED.kickoff, line=EXCLUDED.line,
                        side=EXCLUDED.side, fd_odds=EXCLUDED.fd_odds,
                        model_p=EXCLUDED.model_p, edge_pts=EXCLUDED.edge_pts,
                        residual=EXCLUDED.residual, projection=EXCLUDED.projection,
                        adjusted=EXCLUDED.adjusted, metrics=EXCLUDED.metrics,
                        lock_at=EXCLUDED.lock_at
                    WHERE nfl_picks.result IS NULL
                      AND (nfl_picks.lock_at IS NULL OR nfl_picks.lock_at > NOW())""",
                    row["season"], row["week"], row["player_key"], row["market"],
                    row.get("player"), row.get("player_id"), row.get("position"),
                    row.get("team"), row.get("event"), row.get("kickoff"),
                    row["line"], row["side"], row.get("fd_odds"), row.get("model_p"),
                    row.get("edge_pts"), row.get("residual"), row.get("projection"),
                    row.get("adjusted"), row.get("metrics"), row.get("source", "live"),
                    # _to_dt, not the raw string: lock_at is canonically an ISO
                    # string (one format, shared with sqlite, see base.iso_utc)
                    # and asyncpg refuses str for a timestamptz.
                    _to_dt(row.get("lock_at")),
                )
                n += int(status.rsplit(" ", 1)[-1])
        return n

    async def list_nfl_picks(self, season=None, week=None, result=None,
                             limit: int = 2000) -> list[dict]:
        sql = f"SELECT {NFL_PICK_COLUMNS} FROM nfl_picks"
        where, args = [], []
        if season is not None:
            args.append(season); where.append(f"season = ${len(args)}")
        if week is not None:
            args.append(week); where.append(f"week = ${len(args)}")
        if result is not None:
            args.append(result); where.append(f"result = ${len(args)}")
        if where:
            sql += " WHERE " + " AND ".join(where)
        args.append(limit)
        sql += (" ORDER BY season DESC, week DESC, ABS(edge_pts) DESC "
                f"LIMIT ${len(args)}")
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_nfl_row(r) for r in rows]

    async def settle_nfl_pick(self, season, week, player_key, market,
                              result, actual, open_result=None) -> None:
        """Grade a pick. ``open_result`` grades the same outcome against the
        line and side we first saw, which is a different bet whenever the
        market moved — see nfl/tracking.settle_week."""
        async with self._pool.acquire() as conn:
            await conn.execute(
                """UPDATE nfl_picks SET result = $1, actual = $2, resolved_at = NOW(),
                       open_result = $7
                   WHERE season = $3 AND week = $4 AND player_key = $5
                     AND market = $6""",
                result, actual, season, week, player_key, market, open_result,
            )

    async def delete_nfl_pick(self, season, week, player_key, market) -> int:
        async with self._pool.acquire() as conn:
            tag = await conn.execute(
                """DELETE FROM nfl_picks
                   WHERE season = $1 AND week = $2 AND player_key = $3
                     AND market = $4""",
                season, week, player_key, market,
            )
        # asyncpg returns the command tag, e.g. "DELETE 1".
        try:
            return int(str(tag).rsplit(" ", 1)[-1])
        except (TypeError, ValueError):
            return 0

    async def upsert_nfl_game_predictions(self, rows: list[dict]) -> int:
        if not rows:
            return 0
        async with self._pool.acquire() as conn:
            await conn.executemany(
                """INSERT INTO nfl_game_predictions (season,week,home_team,away_team,event,kickoff,exp_home_points,exp_away_points,exp_total,exp_margin,home_win_p,market_spread,market_total,thin,sim)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)
                   ON CONFLICT (season, week, home_team, away_team) DO UPDATE SET
                       event=EXCLUDED.event, kickoff=EXCLUDED.kickoff, exp_home_points=EXCLUDED.exp_home_points, exp_away_points=EXCLUDED.exp_away_points, exp_total=EXCLUDED.exp_total, exp_margin=EXCLUDED.exp_margin, home_win_p=EXCLUDED.home_win_p, market_spread=EXCLUDED.market_spread, market_total=EXCLUDED.market_total, thin=EXCLUDED.thin, sim=EXCLUDED.sim
                   WHERE nfl_game_predictions.home_score IS NULL""",
                [tuple(r.get(c) for c in ('season', 'week', 'home_team', 'away_team', 'event', 'kickoff', 'exp_home_points', 'exp_away_points', 'exp_total', 'exp_margin', 'home_win_p', 'market_spread', 'market_total', 'thin', 'sim')) for r in rows],
            )
        return len(rows)

    async def list_nfl_game_predictions(self, season=None, week=None) -> list[dict]:
        sql = "SELECT * FROM nfl_game_predictions WHERE 1=1"
        args: list = []
        if season is not None:
            args.append(season); sql += f" AND season = ${len(args)}"
        if week is not None:
            args.append(week); sql += f" AND week = ${len(args)}"
        async with self._pool.acquire() as conn:
            rs = await conn.fetch(sql + " ORDER BY season DESC, week DESC", *args)
        return [dict(r) for r in rs]

    async def settle_nfl_game(self, season, week, home_team, away_team,
                              home_score, away_score) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """UPDATE nfl_game_predictions
                      SET home_score = $1, away_score = $2, resolved_at = NOW()
                    WHERE season = $3 AND week = $4 AND home_team = $5
                      AND away_team = $6""",
                home_score, away_score, season, week, home_team, away_team,
            )

    async def upsert_nfl_snapshot(self, row: dict) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO nfl_board_snapshots (
                    season, week, market, rows, signal_over, signal_under,
                    suggested_over, suggested_under, residual_p10, residual_p50,
                    residual_p90, fit_slope, prob_offset
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
                ON CONFLICT (season, week, market) DO UPDATE SET
                    taken_at=NOW(), rows=EXCLUDED.rows,
                    signal_over=EXCLUDED.signal_over,
                    signal_under=EXCLUDED.signal_under,
                    suggested_over=EXCLUDED.suggested_over,
                    suggested_under=EXCLUDED.suggested_under,
                    residual_p10=EXCLUDED.residual_p10,
                    residual_p50=EXCLUDED.residual_p50,
                    residual_p90=EXCLUDED.residual_p90,
                    fit_slope=EXCLUDED.fit_slope,
                    prob_offset=EXCLUDED.prob_offset""",
                row["season"], row["week"], row["market"], row.get("rows"),
                row.get("signal_over"), row.get("signal_under"),
                row.get("suggested_over"), row.get("suggested_under"),
                row.get("residual_p10"), row.get("residual_p50"),
                row.get("residual_p90"), row.get("fit_slope"),
                row.get("prob_offset"),
            )

    async def list_nfl_snapshots(self, season=None, week=None) -> list[dict]:
        sql = f"SELECT {NFL_SNAPSHOT_COLUMNS} FROM nfl_board_snapshots"
        where, args = [], []
        if season is not None:
            args.append(season); where.append(f"season = ${len(args)}")
        if week is not None:
            args.append(week); where.append(f"week = ${len(args)}")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY season DESC, week DESC, market"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_nfl_row(r) for r in rows]

    async def insert_nfl_card(self, row: dict) -> bool:
        async with self._pool.acquire() as conn:
            status = await conn.execute(
                """INSERT INTO nfl_cards (
                    season, week, legs, leg_count, american, decimal_odds, model_p
                ) VALUES ($1,$2,$3,$4,$5,$6,$7)
                ON CONFLICT (season, week) DO NOTHING""",
                row["season"], row["week"], row["legs"], row["leg_count"],
                row.get("american"), row.get("decimal_odds"), row.get("model_p"),
            )
        return int(status.rsplit(" ", 1)[-1]) > 0

    async def get_nfl_card(self, season: int, week: int):
        async with self._pool.acquire() as conn:
            r = await conn.fetchrow(
                f"SELECT {NFL_CARD_COLUMNS} FROM nfl_cards "
                "WHERE season = $1 AND week = $2", season, week,
            )
        return _nfl_row(r) if r else None

    async def list_nfl_cards(self, season=None, limit: int = 100) -> list[dict]:
        sql = f"SELECT {NFL_CARD_COLUMNS} FROM nfl_cards"
        args: list = []
        if season is not None:
            args.append(season); sql += f" WHERE season = ${len(args)}"
        args.append(limit)
        sql += f" ORDER BY season DESC, week DESC LIMIT ${len(args)}"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_nfl_row(r) for r in rows]

    async def settle_nfl_card(self, season, week, result, legs_won, legs_settled) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """UPDATE nfl_cards SET result = $1, legs_won = $2, legs_settled = $3,
                       resolved_at = NOW()
                   WHERE season = $4 AND week = $5""",
                result, legs_won, legs_settled, season, week,
            )

    async def upsert_nfl_alt_parlay(self, row: dict) -> bool:
        async with self._pool.acquire() as conn:
            status = await conn.execute(
                """INSERT INTO nfl_alt_parlays (
                    season, week, kind, legs, leg_count, american, decimal_odds,
                    model_p, stake
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
                ON CONFLICT (season, week, kind) DO UPDATE SET
                    legs = EXCLUDED.legs, leg_count = EXCLUDED.leg_count,
                    american = EXCLUDED.american, decimal_odds = EXCLUDED.decimal_odds,
                    model_p = EXCLUDED.model_p, stake = EXCLUDED.stake
                WHERE NOT nfl_alt_parlays.frozen AND nfl_alt_parlays.result IS NULL""",
                row["season"], row["week"], row["kind"], row["legs"], row["leg_count"],
                row.get("american"), row.get("decimal_odds"), row.get("model_p"),
                row["stake"],
            )
        return int(status.rsplit(" ", 1)[-1]) > 0

    async def freeze_nfl_alt_parlay(self, season: int, week: int, kind: str) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE nfl_alt_parlays SET frozen = TRUE "
                "WHERE season = $1 AND week = $2 AND kind = $3", season, week, kind)

    async def delete_nfl_alt_parlay(self, season: int, week: int, kind: str) -> bool:
        async with self._pool.acquire() as conn:
            status = await conn.execute(
                "DELETE FROM nfl_alt_parlays WHERE season = $1 AND week = $2 "
                "AND kind = $3 AND NOT frozen AND result IS NULL", season, week, kind)
        return int(status.rsplit(" ", 1)[-1]) > 0

    async def list_nfl_alt_parlays(self, season=None, week=None) -> list[dict]:
        sql = f"SELECT {NFL_ALT_PARLAY_COLUMNS} FROM nfl_alt_parlays WHERE TRUE"
        args: list = []
        if season is not None:
            args.append(season); sql += f" AND season = ${len(args)}"
        if week is not None:
            args.append(week); sql += f" AND week = ${len(args)}"
        sql += " ORDER BY season DESC, week DESC, kind"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_nfl_row(r) for r in rows]

    async def settle_nfl_alt_parlay(self, season, week, kind, result, legs_won,
                                    legs_settled, settled_decimal) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """UPDATE nfl_alt_parlays SET result = $1, legs_won = $2,
                       legs_settled = $3, settled_decimal = $4, resolved_at = NOW()
                   WHERE season = $5 AND week = $6 AND kind = $7""",
                result, legs_won, legs_settled, settled_decimal, season, week, kind)

    async def upsert_nfl_alt_prices(self, rows: list[dict]) -> int:
        if not rows:
            return 0
        cols = ("season", "week", "player_key", "market", "line", "player", "team",
                "event", "kickoff", "odds", "model_p", "p_cal", "edge_pts", "hits4")
        async with self._pool.acquire() as conn:
            await conn.executemany(
                """INSERT INTO nfl_alt_prices (
                    season, week, player_key, market, line, player, team, event,
                    kickoff, odds, model_p, p_cal, edge_pts, hits4, open_odds
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$10)
                ON CONFLICT (season, week, player_key, market, line) DO UPDATE SET
                    odds = EXCLUDED.odds, model_p = EXCLUDED.model_p,
                    p_cal = EXCLUDED.p_cal, edge_pts = EXCLUDED.edge_pts,
                    hits4 = EXCLUDED.hits4, last_seen = NOW()""",
                [tuple(r.get(c) for c in cols) for r in rows],
            )
        return len(rows)

    async def upsert_nfl_paper_ticket(self, row: dict) -> bool:
        cols = ("season", "week", "strategy", "day", "legs", "leg_count",
                "american", "decimal_odds", "model_p", "stake")
        async with self._pool.acquire() as conn:
            status = await conn.execute(
                """INSERT INTO nfl_paper_tickets (
                    season, week, strategy, day, legs, leg_count, american,
                    decimal_odds, model_p, stake
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
                ON CONFLICT (season, week, strategy, day) DO UPDATE SET
                    legs = EXCLUDED.legs, leg_count = EXCLUDED.leg_count,
                    american = EXCLUDED.american,
                    decimal_odds = EXCLUDED.decimal_odds,
                    model_p = EXCLUDED.model_p, stake = EXCLUDED.stake,
                    captured_at = NOW()
                WHERE nfl_paper_tickets.result IS NULL""",
                *[row.get(c) for c in cols])
        return int(status.rsplit(" ", 1)[-1]) > 0

    async def list_nfl_alt_prices(self, season, week=None) -> list[dict]:
        sql = ("SELECT season, week, player_key, market, line, player, team, event, kickoff, open_odds, odds, model_p, p_cal, edge_pts, hits4, first_seen, last_seen "
               "FROM nfl_alt_prices WHERE season = $1")
        args: list = [season]
        if week is not None:
            args.append(week); sql += f" AND week = ${len(args)}"
        sql += " ORDER BY week, player_key, market, line"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        out = []
        for r in rows:
            d = dict(r)
            for k in ("first_seen", "last_seen"):
                if d.get(k) is not None and not isinstance(d[k], str):
                    d[k] = d[k].isoformat()
            out.append(d)
        return out

    async def list_nfl_paper_tickets(self, season=None, week=None) -> list[dict]:
        sql = f"SELECT {NFL_PAPER_COLUMNS} FROM nfl_paper_tickets WHERE TRUE"
        args: list = []
        if season is not None:
            args.append(season); sql += f" AND season = ${len(args)}"
        if week is not None:
            args.append(week); sql += f" AND week = ${len(args)}"
        sql += " ORDER BY day DESC, strategy"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        out = []
        for r in rows:
            d = _nfl_row(r)
            if d.get("captured_at") is not None and not isinstance(d["captured_at"], str):
                d["captured_at"] = d["captured_at"].isoformat()
            out.append(d)
        return out

    async def settle_nfl_paper_ticket(self, season, week, strategy, day, result,
                                      legs_won, legs_settled, settled_decimal,
                                      legs) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """UPDATE nfl_paper_tickets SET result = $1, legs_won = $2,
                       legs_settled = $3, settled_decimal = $4, legs = $5,
                       resolved_at = NOW()
                   WHERE season = $6 AND week = $7 AND strategy = $8 AND day = $9""",
                result, legs_won, legs_settled, settled_decimal, legs,
                season, week, strategy, day)

    async def insert_nfl_placed_bet(self, user_id: str, row: dict) -> int:
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                """INSERT INTO nfl_placed_bets (
                    user_id, season, week, label, source, legs, leg_count,
                    american, decimal_odds, model_p, stake
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11) RETURNING id""",
                user_id,
                *[row.get(c) for c in ("season", "week", "label", "source", "legs",
                                       "leg_count", "american", "decimal_odds",
                                       "model_p", "stake")])

    async def list_nfl_placed_bets(self, season=None, week=None,
                                   user_id=None) -> list[dict]:
        sql = f"SELECT {NFL_PLACED_COLUMNS} FROM nfl_placed_bets WHERE TRUE"
        args: list = []
        if user_id is not None:
            args.append(user_id); sql += f" AND user_id = ${len(args)}"
        if season is not None:
            args.append(season); sql += f" AND season = ${len(args)}"
        if week is not None:
            args.append(week); sql += f" AND week = ${len(args)}"
        sql += " ORDER BY placed_at DESC"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        out = []
        for r in rows:
            d = _nfl_row(r)
            if d.get("placed_at") is not None and not isinstance(d["placed_at"], str):
                d["placed_at"] = d["placed_at"].isoformat()
            out.append(d)
        return out

    async def delete_nfl_placed_bet(self, user_id: str, bet_id: int) -> bool:
        async with self._pool.acquire() as conn:
            status = await conn.execute(
                "DELETE FROM nfl_placed_bets "
                "WHERE id = $1 AND user_id = $2 AND result IS NULL", bet_id, user_id)
        return int(status.rsplit(" ", 1)[-1]) > 0

    async def update_nfl_placed_stake(self, user_id: str, bet_id: int, stake: float) -> bool:
        async with self._pool.acquire() as conn:
            status = await conn.execute(
                "UPDATE nfl_placed_bets SET stake = $1 "
                "WHERE id = $2 AND user_id = $3 AND result IS NULL",
                stake, bet_id, user_id)
        return int(status.rsplit(" ", 1)[-1]) > 0

    async def claim_legacy_data(self, user_id: str, legacy_uids: list[str]) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "UPDATE nfl_placed_bets SET user_id = $1 WHERE user_id = ''", user_id)
            for old in legacy_uids:
                await conn.execute(
                    "UPDATE bets SET user_id = $1 WHERE user_id = $2 AND bet_id "
                    "NOT IN (SELECT bet_id FROM bets WHERE user_id = $1)", user_id, old)
                await conn.execute(
                    "UPDATE sync_state SET user_id = $1 WHERE user_id = $2 AND key "
                    "NOT IN (SELECT key FROM sync_state WHERE user_id = $1)", user_id, old)
                await conn.execute(
                    "UPDATE bankroll_log SET user_id = $1 WHERE user_id = $2", user_id, old)

    async def settle_nfl_placed_bet(self, bet_id, result, legs_won, legs_settled,
                                    settled_decimal) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """UPDATE nfl_placed_bets SET result = $1, legs_won = $2,
                       legs_settled = $3, settled_decimal = $4, resolved_at = NOW()
                   WHERE id = $5""",
                result, legs_won, legs_settled, settled_decimal, bet_id)

    async def update_nfl_card_legs(self, season: int, week: int,
                                   legs: str) -> bool:
        async with self._pool.acquire() as conn:
            status = await conn.execute(
                "UPDATE nfl_cards SET legs = $1 "
                "WHERE season = $2 AND week = $3 AND result IS NULL",
                legs, season, week,
            )
        return int(status.rsplit(" ", 1)[-1]) > 0

    async def insert_parlay(self, row: dict) -> bool:
        from datetime import date as _date
        async with self._pool.acquire() as conn:
            status = await conn.execute(
                """INSERT INTO model_parlays (
                    pick_date, legs, leg_count, american, decimal_odds, model_p
                ) VALUES ($1,$2,$3,$4,$5,$6)
                ON CONFLICT (pick_date) DO NOTHING""",
                _date.fromisoformat(row["pick_date"]), row["legs"],
                row["leg_count"], row.get("american"),
                row.get("decimal_odds"), row.get("model_p"),
            )
        return int(status.rsplit(" ", 1)[-1]) > 0

    async def get_parlay(self, pick_date: str):
        from datetime import date as _date
        async with self._pool.acquire() as conn:
            r = await conn.fetchrow(
                f"SELECT {PARLAY_COLUMNS} FROM model_parlays WHERE pick_date = $1",
                _date.fromisoformat(pick_date),
            )
        return _parlay_row(r) if r else None

    async def list_parlays(self, since=None, limit: int = 400) -> list[dict]:
        from datetime import date as _date
        sql = f"SELECT {PARLAY_COLUMNS} FROM model_parlays"
        args: list = []
        if since:
            sql += " WHERE pick_date >= $1"
            args.append(_date.fromisoformat(since))
        sql += f" ORDER BY pick_date DESC LIMIT ${len(args) + 1}"
        args.append(limit)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_parlay_row(r) for r in rows]

    async def settle_parlay(
        self, pick_date: str, result: str, legs_won: int, legs_settled: int
    ) -> None:
        from datetime import date as _date
        async with self._pool.acquire() as conn:
            await conn.execute(
                """UPDATE model_parlays
                   SET result = $1, legs_won = $2, legs_settled = $3,
                       resolved_at = NOW()
                 WHERE pick_date = $4""",
                result, legs_won, legs_settled, _date.fromisoformat(pick_date),
            )

    async def set_parlay_legs(self, pick_date: str, legs: str) -> None:
        from datetime import date as _date
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE model_parlays SET legs = $1 WHERE pick_date = $2",
                legs, _date.fromisoformat(pick_date))

    async def delete_picks(
        self, screen: str, pick_date: str, unresolved_only: bool = True
    ) -> int:
        from datetime import date as _date
        sql = "DELETE FROM model_picks WHERE screen = $1 AND pick_date = $2"
        if unresolved_only:
            sql += " AND result IS NULL"
        async with self._pool.acquire() as conn:
            status = await conn.execute(sql, screen, _date.fromisoformat(pick_date))
        # asyncpg returns e.g. "DELETE 3"
        return int(status.rsplit(" ", 1)[-1])

    async def list_picks(
        self,
        screen: str,
        since: Optional[str] = None,
        until: Optional[str] = None,
        unresolved_only: bool = False,
        include_metrics: bool = False,
    ) -> list[dict]:
        from datetime import date as _date
        conditions = ["screen = $1"]
        params: list = [screen]
        idx = 2
        if since:
            conditions.append(f"pick_date >= ${idx}")
            params.append(_date.fromisoformat(since))
            idx += 1
        if until:
            conditions.append(f"pick_date <= ${idx}")
            params.append(_date.fromisoformat(until))
            idx += 1
        if unresolved_only:
            conditions.append("result IS NULL")
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {'*' if include_metrics else PICK_COLUMNS} FROM model_picks "
                f"WHERE {' AND '.join(conditions)} "
                "ORDER BY pick_date DESC, rank ASC",
                *params,
            )
        out = []
        for row in rows:
            d = dict(row)
            d["pick_date"] = d["pick_date"].isoformat()
            out.append(d)
        return out

    async def record_screen_run(self, screen: str, pick_date: str, picks: int) -> None:
        from datetime import date as _date
        async with self._pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO screen_runs (screen, pick_date, picks)
                   VALUES ($1, $2, $3)
                   ON CONFLICT (screen, pick_date)
                   DO UPDATE SET picks = EXCLUDED.picks, ran_at = NOW()""",
                screen, _date.fromisoformat(pick_date), picks,
            )

    async def screened_dates(self, screen: str) -> set[str]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT pick_date FROM screen_runs WHERE screen = $1
                   UNION
                   SELECT DISTINCT pick_date FROM model_picks WHERE screen = $1""",
                screen,
            )
        return {row["pick_date"].isoformat() for row in rows}

    async def update_pick_results(
        self, screen: str, pick_date: str, results: list[dict]
    ) -> int:
        from datetime import date as _date
        updated = 0
        pd_date = _date.fromisoformat(pick_date)
        async with self._pool.acquire() as conn:
            for r in results:
                status = await conn.execute(
                    "UPDATE model_picks SET result = $1, hr_actual = $2, "
                    "hits_actual = $3, pa_actual = $4, resolved_at = NOW() "
                    "WHERE screen = $5 AND pick_date = $6 AND batter_id = $7",
                    r["result"], r.get("hr_actual"), r.get("hits_actual"),
                    r.get("pa_actual"), screen, pd_date, r["batter_id"],
                )
                updated += int(status.rsplit(" ", 1)[-1])
        return updated

    def _renumber(self, user_id: str, conditions: list[str], params: list) -> tuple[list[str], list]:
        """Take filter conditions that use $1.. numbering and renumber them to
        start at $2 (since $1 is reserved for user_id). Returns the full
        condition list (with user_id first) and the full param list."""
        all_params = [user_id, *params]
        # Each condition contains exactly one placeholder of the form $N.
        # Bump N by 1 across the board.
        renumbered = []
        for i, cond in enumerate(conditions):
            renumbered.append(cond.replace(f"${i+1}", f"${i+2}"))
        return ["user_id = $1", *renumbered], all_params

    def _build_filters(self, **kwargs) -> tuple[list[str], list]:
        conditions, params = [], []
        idx = 1
        for key in ("status", "league", "sportsbook", "bet_type", "sport"):
            if kwargs.get(key):
                conditions.append(f"{key} = ${idx}")
                params.append(kwargs[key])
                idx += 1
        if kwargs.get("since"):
            conditions.append(f"time_placed >= ${idx}")
            params.append(_to_dt(kwargs["since"]))
            idx += 1
        if kwargs.get("until"):
            conditions.append(f"time_placed <= ${idx}")
            params.append(_to_dt(kwargs["until"]))
            idx += 1
        return conditions, params
