"""SQLite backend — for local development."""

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiosqlite

from .base import (
    NBA_LINE_COLUMNS, NBA_LINES_SCHEMA, NBA_WRITE_COLUMNS, nba_upsert_sql,
    NFL_LINE_COLUMNS, NFL_LINES_SCHEMA, nfl_lines_upsert_sql, _DUPLICATE_IMPORT,
   BetDatabase, NFL_ALT_PARLAY_COLUMNS, NFL_CARD_COLUMNS, NFL_PAPER_COLUMNS, NFL_PLACED_COLUMNS, NFL_GAME_ADDED_COLUMNS,
                   NFL_PICK_ADDED_COLUMNS,
                   NFL_PICK_COLUMNS, iso_utc,
                   NFL_SNAPSHOT_COLUMNS, PARLAY_COLUMNS, PICK_COLUMNS)

def _card_row(row) -> dict:
    """Normalise an ``nfl_cards`` row: ``legs`` back to a list.

    SQLite stores it as TEXT and hands it back as a string, while the Postgres
    backend decodes its JSONB in ``_card_row`` there. Without this the two
    backends disagree about the type of a field every caller iterates, and the
    failure is not a type error anywhere useful — ``for leg in legs`` walks the
    *characters* of the JSON and dies on ``leg["player_key"]``, so settlement
    and the track record's leg join both break on a dev database and neither
    does in production.
    """
    d = dict(row)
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
    odds REAL,
    closing_line REAL,
    ev REAL,
    stake REAL NOT NULL,
    profit REAL DEFAULT 0.0,
    time_placed TEXT,
    time_settled TEXT,
    sport TEXT,
    league TEXT,
    bet_info TEXT,
    legs TEXT,
    leg_count INTEGER DEFAULT 1,
    tags TEXT,
    source TEXT DEFAULT 'fanduel',
    raw_json TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, bet_id)
);
CREATE TABLE IF NOT EXISTS bankroll_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    timestamp TEXT DEFAULT (datetime('now')),
    sportsbook TEXT, balance REAL,
    deposit REAL DEFAULT 0.0, withdrawal REAL DEFAULT 0.0, note TEXT
);
CREATE TABLE IF NOT EXISTS sync_state (
    user_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT,
    updated_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, key)
);
CREATE TABLE IF NOT EXISTS model_picks (
    screen TEXT NOT NULL,
    pick_date TEXT NOT NULL,
    batter_id INTEGER NOT NULL,
    batter TEXT,
    team TEXT,
    pitcher_id INTEGER,
    opposing_pitcher TEXT,
    venue TEXT,
    score REAL,
    rank INTEGER,
    tags TEXT,
    metrics TEXT,
    source TEXT DEFAULT 'live',
    result TEXT,
    hr_actual INTEGER,
    hits_actual INTEGER,
    pa_actual INTEGER,
    created_at TEXT DEFAULT (datetime('now')),
    resolved_at TEXT,
    PRIMARY KEY (screen, pick_date, batter_id)
);
CREATE TABLE IF NOT EXISTS model_parlays (
    pick_date TEXT PRIMARY KEY,
    legs TEXT NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds REAL,
    model_p REAL,
    created_at TEXT DEFAULT (datetime('now')),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    resolved_at TEXT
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
    line REAL NOT NULL,
    side TEXT NOT NULL,
    fd_odds INTEGER,
    model_p REAL,
    edge_pts REAL,
    residual REAL,
    projection REAL,
    adjusted REAL,
    metrics TEXT,
    source TEXT DEFAULT 'live',
    result TEXT,
    actual REAL,
    created_at TEXT DEFAULT (datetime('now')),
    resolved_at TEXT,
    -- Text, compared as text; see base.iso_utc for why that is safe here.
    lock_at TEXT,
    open_line REAL,
    open_side TEXT,
    open_odds INTEGER,
    open_adjusted REAL,
    open_edge_pts REAL,
    open_result TEXT,
    PRIMARY KEY (season, week, player_key, market)
);
CREATE TABLE IF NOT EXISTS nfl_board_snapshots (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    market TEXT NOT NULL,
    taken_at TEXT DEFAULT (datetime('now')),
    rows INTEGER,
    signal_over INTEGER,
    signal_under INTEGER,
    suggested_over INTEGER,
    suggested_under INTEGER,
    residual_p10 REAL,
    residual_p50 REAL,
    residual_p90 REAL,
    fit_slope REAL,
    prob_offset REAL,
    PRIMARY KEY (season, week, market)
);
CREATE TABLE IF NOT EXISTS nfl_game_predictions (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    home_team TEXT NOT NULL,
    away_team TEXT NOT NULL,
    event TEXT,
    kickoff TEXT,
    exp_home_points REAL,
    exp_away_points REAL,
    exp_total REAL,
    exp_margin REAL,
    home_win_p REAL,
    market_spread REAL,
    market_total REAL,
    thin INTEGER,
    created_at TEXT DEFAULT (datetime('now')),
    home_score INTEGER,
    away_score INTEGER,
    resolved_at TEXT,
    PRIMARY KEY (season, week, home_team, away_team)
);

CREATE TABLE IF NOT EXISTS nfl_alt_parlays (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    kind TEXT NOT NULL,
    legs TEXT NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds REAL,
    model_p REAL,
    stake REAL NOT NULL,
    frozen INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now')),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    settled_decimal REAL,
    resolved_at TEXT,
    PRIMARY KEY (season, week, kind)
);
CREATE TABLE IF NOT EXISTS nfl_alt_prices (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    player_key TEXT NOT NULL,
    market TEXT NOT NULL,
    line REAL NOT NULL,
    player TEXT,
    team TEXT,
    event TEXT,
    kickoff TEXT,
    open_odds INTEGER,
    odds INTEGER,
    model_p REAL,
    p_cal REAL,
    edge_pts REAL,
    hits4 INTEGER,
    first_seen TEXT DEFAULT (datetime('now')),
    last_seen TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (season, week, player_key, market, line)
);
CREATE TABLE IF NOT EXISTS nfl_paper_tickets (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    strategy TEXT NOT NULL,
    day TEXT NOT NULL,
    legs TEXT NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds REAL,
    model_p REAL,
    stake REAL NOT NULL,
    captured_at TEXT DEFAULT (datetime('now')),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    settled_decimal REAL,
    resolved_at TEXT,
    PRIMARY KEY (season, week, strategy, day)
);
CREATE TABLE IF NOT EXISTS nfl_placed_bets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    label TEXT,
    source TEXT,
    legs TEXT NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds REAL,
    model_p REAL,
    stake REAL NOT NULL,
    placed_at TEXT DEFAULT (datetime('now')),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    settled_decimal REAL,
    resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS nfl_cards (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    legs TEXT NOT NULL,
    leg_count INTEGER NOT NULL,
    american INTEGER,
    decimal_odds REAL,
    model_p REAL,
    created_at TEXT DEFAULT (datetime('now')),
    result TEXT,
    legs_won INTEGER,
    legs_settled INTEGER,
    resolved_at TEXT,
    PRIMARY KEY (season, week)
);
CREATE TABLE IF NOT EXISTS screen_runs (
    screen TEXT NOT NULL,
    pick_date TEXT NOT NULL,
    picks INTEGER NOT NULL DEFAULT 0,
    ran_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (screen, pick_date)
);
CREATE INDEX IF NOT EXISTS idx_model_picks_screen_date ON model_picks(screen, pick_date);
CREATE INDEX IF NOT EXISTS idx_model_picks_result ON model_picks(result);
CREATE INDEX IF NOT EXISTS idx_nfl_picks_week ON nfl_picks(season, week);
CREATE INDEX IF NOT EXISTS idx_nfl_picks_result ON nfl_picks(result);
CREATE INDEX IF NOT EXISTS idx_bets_user_id ON bets(user_id);
CREATE INDEX IF NOT EXISTS idx_bets_status ON bets(status);
CREATE INDEX IF NOT EXISTS idx_bets_league ON bets(league);
CREATE INDEX IF NOT EXISTS idx_bets_sportsbook ON bets(sportsbook);
CREATE INDEX IF NOT EXISTS idx_bets_time_placed ON bets(time_placed);
CREATE INDEX IF NOT EXISTS idx_bets_bet_type ON bets(bet_type);
CREATE INDEX IF NOT EXISTS idx_bankroll_user_id ON bankroll_log(user_id);
"""


async def _has_user_id_column(db: aiosqlite.Connection, table: str) -> bool:
    cursor = await db.execute(f"PRAGMA table_info({table})")
    cols = [row["name"] for row in await cursor.fetchall()]
    return "user_id" in cols


async def _table_exists(db: aiosqlite.Connection, table: str) -> bool:
    cursor = await db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    )
    return await cursor.fetchone() is not None


class SQLiteDatabase(BetDatabase):
    def __init__(self, url: str):
        # url: "sqlite:///path/to/db" or "sqlite:///~/.sharp-edge/bets.db"
        path_str = url.replace("sqlite:///", "")
        self.db_path = Path(path_str).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db: Optional[aiosqlite.Connection] = None

    async def connect(self) -> None:
        self._db = await aiosqlite.connect(str(self.db_path))
        self._db.row_factory = aiosqlite.Row

        # Detect old schema (no user_id column on bets) and wipe so the new
        # multi-user schema can take its place. One-shot migration.
        if await _table_exists(self._db, "bets") and not await _has_user_id_column(
            self._db, "bets"
        ):
            await self._db.executescript(
                "DROP TABLE IF EXISTS bets;"
                "DROP TABLE IF EXISTS bankroll_log;"
                "DROP TABLE IF EXISTS sync_state;"
            )

        await self._db.executescript(SCHEMA)
        await self._db.execute(NBA_LINES_SCHEMA)
        await self._db.execute(NFL_LINES_SCHEMA)
        # SQLite has no ADD COLUMN IF NOT EXISTS, so ask first. Same list the
        # postgres backend alters with, so the two cannot drift apart.
        cur = await self._db.execute("PRAGMA table_info(nfl_picks)")
        have = {r[1] for r in await cur.fetchall()}
        for name, _, lite_type in NFL_PICK_ADDED_COLUMNS:
            if name not in have:
                await self._db.execute(
                    f"ALTER TABLE nfl_picks ADD COLUMN {name} {lite_type}")
        cur = await self._db.execute("PRAGMA table_info(nfl_game_predictions)")
        have = {r[1] for r in await cur.fetchall()}
        for name, _, lite_type in NFL_GAME_ADDED_COLUMNS:
            if name not in have:
                await self._db.execute(
                    f"ALTER TABLE nfl_game_predictions ADD COLUMN {name} {lite_type}")
        # '' marks a bet from before placed bets had an owner; it shows to
        # nobody until claim_legacy_data gives it one.
        if not await _has_user_id_column(self._db, "nfl_placed_bets"):
            await self._db.execute(
                "ALTER TABLE nfl_placed_bets ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")
        await self._db.commit()

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    async def upsert_bet(self, user_id: str, bet: dict) -> None:
        params = {**bet, "user_id": user_id}
        await self._db.execute(
            """INSERT INTO bets (
                user_id, bet_id, sportsbook, bet_type, status, odds, closing_line, ev,
                stake, profit, time_placed, time_settled, sport, league,
                bet_info, legs, leg_count, tags, source, raw_json, updated_at
            ) VALUES (
                :user_id, :bet_id, :sportsbook, :bet_type, :status, :odds, :closing_line, :ev,
                :stake, :profit, :time_placed, :time_settled, :sport, :league,
                :bet_info, :legs, :leg_count, :tags, :source, :raw_json, datetime('now')
            ) ON CONFLICT(user_id, bet_id) DO UPDATE SET
                status=excluded.status, profit=excluded.profit,
                time_settled=excluded.time_settled, closing_line=excluded.closing_line,
                ev=excluded.ev, raw_json=excluded.raw_json, updated_at=datetime('now')
            """,
            params,
        )
        await self._db.commit()

    async def upsert_bets(self, user_id: str, bets: list[dict]) -> int:
        for bet in bets:
            await self.upsert_bet(user_id, bet)
        return len(bets)

    async def query_bets(self, user_id: str, **kwargs) -> list[dict]:
        conditions, params = self._build_filters(**kwargs)
        conditions.insert(0, "user_id = ?")
        params.insert(0, user_id)
        where = f"WHERE {' AND '.join(conditions)}"
        limit = kwargs.get("limit", 500)
        offset = kwargs.get("offset", 0)
        query = f"SELECT * FROM bets {where} ORDER BY time_placed DESC LIMIT ? OFFSET ?"
        cursor = await self._db.execute(query, (*params, limit, offset))
        return [dict(row) for row in await cursor.fetchall()]

    async def get_summary_stats(self, user_id: str, **kwargs) -> dict:
        conditions = ["user_id = ?", "status IN ('SETTLED_WIN', 'SETTLED_LOSS')"]
        params = [user_id]
        for key in ("league", "sportsbook", "bet_type", "since"):
            val = kwargs.get(key)
            if val:
                col = "time_placed" if key == "since" else key
                op = ">=" if key == "since" else "="
                conditions.append(f"{col} {op} ?")
                params.append(val)
        where = f"WHERE {' AND '.join(conditions)}"
        cursor = await self._db.execute(
            f"""SELECT COUNT(*) as total_bets,
                SUM(CASE WHEN status='SETTLED_WIN' THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN status='SETTLED_LOSS' THEN 1 ELSE 0 END) as losses,
                SUM(stake) as total_wagered, SUM(profit) as net_profit,
                AVG(odds) as avg_odds, AVG(stake) as avg_stake,
                MIN(time_placed) as first_bet, MAX(time_placed) as last_bet
            FROM bets {where}""",
            params,
        )
        row = dict(await cursor.fetchone())
        wag = row.get("total_wagered") or 0
        row["roi_pct"] = round((row["net_profit"] / wag) * 100, 2) if wag > 0 else 0.0
        return row

    async def get_breakdown(
        self, user_id: str, group_by: str = "league", since: Optional[str] = None
    ) -> list[dict]:
        valid = {"league", "sportsbook", "bet_type", "sport"}
        if group_by not in valid:
            raise ValueError(f"group_by must be one of {valid}")
        conditions = ["user_id = ?", "status IN ('SETTLED_WIN', 'SETTLED_LOSS')"]
        params = [user_id]
        if since:
            conditions.append("time_placed >= ?")
            params.append(since)
        where = f"WHERE {' AND '.join(conditions)}"
        cursor = await self._db.execute(
            f"""SELECT {group_by}, COUNT(*) as total_bets,
                SUM(CASE WHEN status='SETTLED_WIN' THEN 1 ELSE 0 END) as wins,
                SUM(stake) as total_wagered, SUM(profit) as net_profit
            FROM bets {where} GROUP BY {group_by} ORDER BY net_profit DESC""",
            params,
        )
        results = []
        for row in await cursor.fetchall():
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
        conditions = ["user_id = ?", "status IN ('SETTLED_WIN', 'SETTLED_LOSS')"]
        params = [user_id]
        if since:
            conditions.append("time_placed >= ?")
            params.append(since)
        if until:
            # Date-only means through the end of that day; a bare "YYYY-MM-DD"
            # sorts before every timestamp on it and would drop the day.
            conditions.append("time_placed <= ?")
            params.append(f"{until}T23:59:59.999999" if len(until) == 10 else until)
        book = ", sportsbook" if by_book else ""
        where = f"WHERE {' AND '.join(conditions)}"
        cursor = await self._db.execute(
            f"""SELECT date(time_placed) as day{book}, COUNT(*) as total_bets,
                SUM(CASE WHEN status='SETTLED_WIN' THEN 1 ELSE 0 END) as wins,
                SUM(stake) as wagered, SUM(profit) as net_profit
            FROM bets {where} GROUP BY date(time_placed){book} ORDER BY day{book}""",
            params,
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def get_sync_state(self, user_id: str, key: str) -> Optional[str]:
        cursor = await self._db.execute(
            "SELECT value FROM sync_state WHERE user_id = ? AND key = ?",
            (user_id, key),
        )
        row = await cursor.fetchone()
        return row["value"] if row else None

    async def set_sync_state(self, user_id: str, key: str, value: str) -> None:
        await self._db.execute(
            "INSERT INTO sync_state (user_id, key, value, updated_at) "
            "VALUES (?, ?, ?, datetime('now')) "
            "ON CONFLICT(user_id, key) DO UPDATE SET "
            "value=excluded.value, updated_at=datetime('now')",
            (user_id, key, value),
        )
        await self._db.commit()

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
        inserted = 0
        for r in rows:
            cursor = await self._db.execute(
                """INSERT INTO model_picks (
                    screen, pick_date, batter_id, batter, team, pitcher_id,
                    opposing_pitcher, venue, score, rank, tags, metrics, source
                ) VALUES (
                    :screen, :pick_date, :batter_id, :batter, :team, :pitcher_id,
                    :opposing_pitcher, :venue, :score, :rank, :tags, :metrics, :source
                ) ON CONFLICT(screen, pick_date, batter_id) DO NOTHING""",
                r,
            )
            inserted += cursor.rowcount if cursor.rowcount > 0 else 0
        await self._db.commit()
        return inserted

    async def list_sync_state(self, key: str) -> list[tuple[str, str]]:
        cur = await self._db.execute(
            "SELECT user_id, value FROM sync_state WHERE key = ? AND value <> ''", (key,))
        return [(r[0], r[1]) for r in await cur.fetchall()]

    async def drop_duplicate_imports(self, user_id: str) -> int:
        cur = await self._db.execute(_DUPLICATE_IMPORT.format(
            u="?", gap="(julianday(s.time_placed) - julianday(bets.time_placed)) * 86400"),
            (user_id,))
        await self._db.commit()
        return cur.rowcount or 0

    async def upsert_nfl_lines(self, rows: list[dict]) -> None:
        await self._db.executemany(
            nfl_lines_upsert_sql(lambda i: "?"),
            [tuple(r.get(c) for c in NFL_LINE_COLUMNS) for r in rows])
        await self._db.commit()

    async def list_nfl_lines(self, season, week=None) -> list[dict]:
        cur = await self._db.execute(
            f"SELECT {', '.join(NFL_LINE_COLUMNS)} FROM nfl_lines "
            "WHERE season = ? AND (? IS NULL OR week = ?) ORDER BY week, player_key",
            (season, week, week))
        return [dict(r) for r in await cur.fetchall()]

    # ---------------- NBA ----------------

    async def upsert_nba_lines(self, rows: list[dict], now: str) -> None:
        await self._db.executemany(
            nba_upsert_sql(lambda i: "?"),
            [(*(r.get(c) for c in NBA_WRITE_COLUMNS), now) for r in rows])
        await self._db.commit()

    async def list_nba_lines(self, since=None, until=None, picks_only=False,
                             unsettled_only=False) -> list[dict]:
        where, args = ["1 = 1"], []
        if since is not None:
            where.append("pick_date >= ?"); args.append(since)
        if until is not None:
            where.append("pick_date <= ?"); args.append(until)
        if picks_only:
            where.append("picked_at IS NOT NULL")
        if unsettled_only:
            where.append("settled_at IS NULL")
        cur = await self._db.execute(
            f"SELECT {NBA_LINE_COLUMNS} FROM nba_lines WHERE {' AND '.join(where)} "
            "ORDER BY pick_date DESC, pick_edge DESC", args)
        return [dict(r) for r in await cur.fetchall()]

    async def set_nba_card(self, pick_date: str, legs: list[tuple[str, str]]) -> bool:
        cur = await self._db.execute(
            "SELECT 1 FROM nba_lines WHERE pick_date = ? AND on_card = 1 LIMIT 1",
            (pick_date,))
        if await cur.fetchone():
            return False
        await self._db.executemany(
            "UPDATE nba_lines SET on_card = 1 "
            "WHERE pick_date = ? AND player_key = ? AND market = ?",
            [(pick_date, *leg) for leg in legs])
        await self._db.commit()
        return True

    async def settle_nba_lines(self, rows: list[dict], now: str) -> None:
        await self._db.executemany(
            "UPDATE nba_lines SET actual = ?, result = ?, settled_at = ? "
            "WHERE pick_date = ? AND player_key = ? AND market = ?",
            [(r["actual"], r["result"], now, r["pick_date"], r["player_key"],
              r["market"]) for r in rows])
        await self._db.commit()

    # ---------------- NFL ----------------

    async def upsert_nfl_picks(self, rows: list[dict]) -> int:
        if not rows:
            return 0
        now = iso_utc(datetime.now(timezone.utc))
        n = 0
        for row in rows:
            cursor = await self._db.execute(
                """INSERT INTO nfl_picks (
                    season, week, player_key, market, player, player_id, position,
                    team, event, kickoff, line, side, fd_odds, model_p, edge_pts,
                    residual, projection, adjusted, metrics, source, lock_at,
                    open_line, open_side, open_odds, open_adjusted, open_edge_pts
                ) VALUES (
                    :season, :week, :player_key, :market, :player, :player_id, :position,
                    :team, :event, :kickoff, :line, :side, :fd_odds, :model_p, :edge_pts,
                    :residual, :projection, :adjusted, :metrics, :source, :lock_at,
                    :line, :side, :fd_odds, :adjusted, :edge_pts
                ) ON CONFLICT(season, week, player_key, market) DO UPDATE SET
                    player=excluded.player, position=excluded.position,
                    team=excluded.team, event=excluded.event, kickoff=excluded.kickoff,
                    line=excluded.line, side=excluded.side, fd_odds=excluded.fd_odds,
                    model_p=excluded.model_p, edge_pts=excluded.edge_pts,
                    residual=excluded.residual, projection=excluded.projection,
                    adjusted=excluded.adjusted, metrics=excluded.metrics,
                    lock_at=excluded.lock_at
                WHERE nfl_picks.result IS NULL
                  AND (nfl_picks.lock_at IS NULL OR nfl_picks.lock_at > :lock_now)""",
                # The open_* columns are deliberately absent from DO UPDATE: the
                # opening number is written once and the database is what stops
                # a later board overwriting it.
                {**row, "lock_now": now, "lock_at": row.get("lock_at")},
            )
            n += cursor.rowcount or 0
        await self._db.commit()
        return n

    async def list_nfl_picks(self, season=None, week=None, result=None,
                             limit: int = 2000) -> list[dict]:
        sql = f"SELECT {NFL_PICK_COLUMNS} FROM nfl_picks"
        where, args = [], []
        if season is not None:
            where.append("season = ?"); args.append(season)
        if week is not None:
            where.append("week = ?"); args.append(week)
        if result is not None:
            where.append("result = ?"); args.append(result)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY season DESC, week DESC, ABS(edge_pts) DESC LIMIT ?"
        args.append(limit)
        cursor = await self._db.execute(sql, args)
        return [dict(r) for r in await cursor.fetchall()]

    async def settle_nfl_pick(self, season, week, player_key, market,
                              result, actual, open_result=None) -> None:
        await self._db.execute(
            """UPDATE nfl_picks SET result = ?, actual = ?,
                   resolved_at = datetime('now'), open_result = ?
               WHERE season = ? AND week = ? AND player_key = ? AND market = ?""",
            (result, actual, open_result, season, week, player_key, market),
        )
        await self._db.commit()

    async def delete_nfl_pick(self, season, week, player_key, market) -> int:
        cur = await self._db.execute(
            """DELETE FROM nfl_picks
               WHERE season = ? AND week = ? AND player_key = ? AND market = ?""",
            (season, week, player_key, market),
        )
        await self._db.commit()
        return cur.rowcount or 0

    async def upsert_nfl_game_predictions(self, rows: list[dict]) -> int:
        n = 0
        for r in rows:
            await self._db.execute(
                """INSERT INTO nfl_game_predictions (season,week,home_team,away_team,event,kickoff,exp_home_points,exp_away_points,exp_total,exp_margin,home_win_p,market_spread,market_total,thin,sim)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(season, week, home_team, away_team) DO UPDATE SET
                       event=excluded.event, kickoff=excluded.kickoff, exp_home_points=excluded.exp_home_points, exp_away_points=excluded.exp_away_points, exp_total=excluded.exp_total, exp_margin=excluded.exp_margin, home_win_p=excluded.home_win_p, market_spread=excluded.market_spread, market_total=excluded.market_total, thin=excluded.thin, sim=excluded.sim
                   WHERE nfl_game_predictions.home_score IS NULL""",
                tuple(r.get(c) for c in ('season', 'week', 'home_team', 'away_team', 'event', 'kickoff', 'exp_home_points', 'exp_away_points', 'exp_total', 'exp_margin', 'home_win_p', 'market_spread', 'market_total', 'thin', 'sim')),
            )
            n += 1
        await self._db.commit()
        return n

    async def list_nfl_game_predictions(self, season=None, week=None) -> list[dict]:
        sql = "SELECT * FROM nfl_game_predictions WHERE 1=1"
        args: list = []
        if season is not None:
            sql += " AND season = ?"; args.append(season)
        if week is not None:
            sql += " AND week = ?"; args.append(week)
        cur = await self._db.execute(sql + " ORDER BY season DESC, week DESC", args)
        return [dict(r) for r in await cur.fetchall()]

    async def settle_nfl_game(self, season, week, home_team, away_team,
                              home_score, away_score) -> None:
        await self._db.execute(
            """UPDATE nfl_game_predictions
                  SET home_score = ?, away_score = ?, resolved_at = datetime('now')
                WHERE season = ? AND week = ? AND home_team = ? AND away_team = ?""",
            (home_score, away_score, season, week, home_team, away_team),
        )
        await self._db.commit()

    async def upsert_nfl_snapshot(self, row: dict) -> None:
        await self._db.execute(
            """INSERT INTO nfl_board_snapshots (
                season, week, market, rows, signal_over, signal_under,
                suggested_over, suggested_under, residual_p10, residual_p50,
                residual_p90, fit_slope, prob_offset
            ) VALUES (
                :season, :week, :market, :rows, :signal_over, :signal_under,
                :suggested_over, :suggested_under, :residual_p10, :residual_p50,
                :residual_p90, :fit_slope, :prob_offset
            ) ON CONFLICT(season, week, market) DO UPDATE SET
                taken_at=datetime('now'), rows=excluded.rows,
                signal_over=excluded.signal_over, signal_under=excluded.signal_under,
                suggested_over=excluded.suggested_over,
                suggested_under=excluded.suggested_under,
                residual_p10=excluded.residual_p10, residual_p50=excluded.residual_p50,
                residual_p90=excluded.residual_p90, fit_slope=excluded.fit_slope,
                prob_offset=excluded.prob_offset""",
            row,
        )
        await self._db.commit()

    async def list_nfl_snapshots(self, season=None, week=None) -> list[dict]:
        sql = f"SELECT {NFL_SNAPSHOT_COLUMNS} FROM nfl_board_snapshots"
        where, args = [], []
        if season is not None:
            where.append("season = ?"); args.append(season)
        if week is not None:
            where.append("week = ?"); args.append(week)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY season DESC, week DESC, market"
        cursor = await self._db.execute(sql, args)
        return [dict(r) for r in await cursor.fetchall()]

    async def insert_nfl_card(self, row: dict) -> bool:
        cursor = await self._db.execute(
            """INSERT INTO nfl_cards (
                season, week, legs, leg_count, american, decimal_odds, model_p
            ) VALUES (
                :season, :week, :legs, :leg_count, :american, :decimal_odds, :model_p
            ) ON CONFLICT(season, week) DO NOTHING""",
            row,
        )
        await self._db.commit()
        return bool(cursor.rowcount)

    async def get_nfl_card(self, season: int, week: int):
        cursor = await self._db.execute(
            f"SELECT {NFL_CARD_COLUMNS} FROM nfl_cards WHERE season = ? AND week = ?",
            (season, week),
        )
        r = await cursor.fetchone()
        return _card_row(r) if r else None

    async def list_nfl_cards(self, season=None, limit: int = 100) -> list[dict]:
        sql = f"SELECT {NFL_CARD_COLUMNS} FROM nfl_cards"
        args: list = []
        if season is not None:
            sql += " WHERE season = ?"
            args.append(season)
        sql += " ORDER BY season DESC, week DESC LIMIT ?"
        args.append(limit)
        cursor = await self._db.execute(sql, args)
        return [_card_row(r) for r in await cursor.fetchall()]

    async def settle_nfl_card(self, season, week, result, legs_won, legs_settled) -> None:
        await self._db.execute(
            """UPDATE nfl_cards SET result = ?, legs_won = ?, legs_settled = ?,
                   resolved_at = datetime('now')
               WHERE season = ? AND week = ?""",
            (result, legs_won, legs_settled, season, week),
        )
        await self._db.commit()

    async def upsert_nfl_alt_parlay(self, row: dict) -> bool:
        cursor = await self._db.execute(
            """INSERT INTO nfl_alt_parlays (
                season, week, kind, legs, leg_count, american, decimal_odds,
                model_p, stake
            ) VALUES (:season, :week, :kind, :legs, :leg_count, :american,
                      :decimal_odds, :model_p, :stake)
            ON CONFLICT(season, week, kind) DO UPDATE SET
                legs = excluded.legs, leg_count = excluded.leg_count,
                american = excluded.american, decimal_odds = excluded.decimal_odds,
                model_p = excluded.model_p, stake = excluded.stake
            WHERE NOT nfl_alt_parlays.frozen AND nfl_alt_parlays.result IS NULL""",
            {k: row.get(k) for k in ("season", "week", "kind", "legs", "leg_count",
                                     "american", "decimal_odds", "model_p", "stake")},
        )
        await self._db.commit()
        return bool(cursor.rowcount)

    async def freeze_nfl_alt_parlay(self, season: int, week: int, kind: str) -> None:
        await self._db.execute(
            "UPDATE nfl_alt_parlays SET frozen = 1 "
            "WHERE season = ? AND week = ? AND kind = ?", (season, week, kind))
        await self._db.commit()

    async def delete_nfl_alt_parlay(self, season: int, week: int, kind: str) -> bool:
        cursor = await self._db.execute(
            "DELETE FROM nfl_alt_parlays WHERE season = ? AND week = ? AND kind = ? "
            "AND NOT frozen AND result IS NULL", (season, week, kind))
        await self._db.commit()
        return bool(cursor.rowcount)

    async def list_nfl_alt_parlays(self, season=None, week=None) -> list[dict]:
        sql = f"SELECT {NFL_ALT_PARLAY_COLUMNS} FROM nfl_alt_parlays WHERE 1=1"
        args: list = []
        if season is not None:
            sql += " AND season = ?"; args.append(season)
        if week is not None:
            sql += " AND week = ?"; args.append(week)
        sql += " ORDER BY season DESC, week DESC, kind"
        cursor = await self._db.execute(sql, args)
        out = []
        for r in await cursor.fetchall():
            d = _card_row(r)
            d["frozen"] = bool(d.get("frozen"))
            out.append(d)
        return out

    async def settle_nfl_alt_parlay(self, season, week, kind, result, legs_won,
                                    legs_settled, settled_decimal) -> None:
        await self._db.execute(
            """UPDATE nfl_alt_parlays SET result = ?, legs_won = ?, legs_settled = ?,
                   settled_decimal = ?, resolved_at = datetime('now')
               WHERE season = ? AND week = ? AND kind = ?""",
            (result, legs_won, legs_settled, settled_decimal, season, week, kind))
        await self._db.commit()

    async def upsert_nfl_alt_prices(self, rows: list[dict]) -> int:
        if not rows:
            return 0
        cols = ("season", "week", "player_key", "market", "line", "player", "team",
                "event", "kickoff", "odds", "model_p", "p_cal", "edge_pts", "hits4")
        await self._db.executemany(
            """INSERT INTO nfl_alt_prices (
                season, week, player_key, market, line, player, team, event,
                kickoff, odds, model_p, p_cal, edge_pts, hits4, open_odds
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(season, week, player_key, market, line) DO UPDATE SET
                odds = excluded.odds, model_p = excluded.model_p,
                p_cal = excluded.p_cal, edge_pts = excluded.edge_pts,
                hits4 = excluded.hits4, last_seen = datetime('now')""",
            [tuple(r.get(c) for c in cols) + (r.get("odds"),) for r in rows],
        )
        await self._db.commit()
        return len(rows)

    async def upsert_nfl_paper_ticket(self, row: dict) -> bool:
        cursor = await self._db.execute(
            """INSERT INTO nfl_paper_tickets (
                season, week, strategy, day, legs, leg_count, american,
                decimal_odds, model_p, stake
            ) VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(season, week, strategy, day) DO UPDATE SET
                legs = excluded.legs, leg_count = excluded.leg_count,
                american = excluded.american, decimal_odds = excluded.decimal_odds,
                model_p = excluded.model_p, stake = excluded.stake,
                captured_at = datetime('now')
            WHERE nfl_paper_tickets.result IS NULL""",
            tuple(row.get(c) for c in ("season", "week", "strategy", "day", "legs",
                                       "leg_count", "american", "decimal_odds",
                                       "model_p", "stake")))
        await self._db.commit()
        return bool(cursor.rowcount)

    async def list_nfl_alt_prices(self, season, week=None) -> list[dict]:
        sql = ("SELECT season, week, player_key, market, line, player, team, event, kickoff, open_odds, odds, model_p, p_cal, edge_pts, hits4, first_seen, last_seen "
               "FROM nfl_alt_prices WHERE season = ?")
        args: list = [season]
        if week is not None:
            sql += " AND week = ?"; args.append(week)
        sql += " ORDER BY week, player_key, market, line"
        cursor = await self._db.execute(sql, args)
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, r)) for r in await cursor.fetchall()]

    async def list_nfl_paper_tickets(self, season=None, week=None) -> list[dict]:
        sql = f"SELECT {NFL_PAPER_COLUMNS} FROM nfl_paper_tickets WHERE 1=1"
        args: list = []
        if season is not None:
            sql += " AND season = ?"; args.append(season)
        if week is not None:
            sql += " AND week = ?"; args.append(week)
        sql += " ORDER BY day DESC, strategy"
        cursor = await self._db.execute(sql, args)
        return [_card_row(r) for r in await cursor.fetchall()]

    async def settle_nfl_paper_ticket(self, season, week, strategy, day, result,
                                      legs_won, legs_settled, settled_decimal,
                                      legs) -> None:
        await self._db.execute(
            """UPDATE nfl_paper_tickets SET result = ?, legs_won = ?, legs_settled = ?,
                   settled_decimal = ?, legs = ?, resolved_at = datetime('now')
               WHERE season = ? AND week = ? AND strategy = ? AND day = ?""",
            (result, legs_won, legs_settled, settled_decimal, legs,
             season, week, strategy, day))
        await self._db.commit()

    async def insert_nfl_placed_bet(self, user_id: str, row: dict) -> int:
        cursor = await self._db.execute(
            """INSERT INTO nfl_placed_bets (
                user_id, season, week, label, source, legs, leg_count,
                american, decimal_odds, model_p, stake
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (user_id,) + tuple(row.get(c) for c in ("season", "week", "label", "source", "legs",
                                       "leg_count", "american", "decimal_odds",
                                       "model_p", "stake")))
        await self._db.commit()
        return cursor.lastrowid

    async def list_nfl_placed_bets(self, season=None, week=None,
                                   user_id=None) -> list[dict]:
        sql = f"SELECT {NFL_PLACED_COLUMNS} FROM nfl_placed_bets WHERE 1=1"
        args: list = []
        if user_id is not None:
            sql += " AND user_id = ?"; args.append(user_id)
        if season is not None:
            sql += " AND season = ?"; args.append(season)
        if week is not None:
            sql += " AND week = ?"; args.append(week)
        sql += " ORDER BY placed_at DESC, id DESC"
        cursor = await self._db.execute(sql, args)
        return [_card_row(r) for r in await cursor.fetchall()]

    async def delete_nfl_placed_bet(self, user_id: str, bet_id: int) -> bool:
        cursor = await self._db.execute(
            "DELETE FROM nfl_placed_bets "
            "WHERE id = ? AND user_id = ? AND result IS NULL", (bet_id, user_id))
        await self._db.commit()
        return bool(cursor.rowcount)

    async def update_nfl_placed_stake(self, user_id: str, bet_id: int, stake: float) -> bool:
        cursor = await self._db.execute(
            "UPDATE nfl_placed_bets SET stake = ? "
            "WHERE id = ? AND user_id = ? AND result IS NULL",
            (stake, bet_id, user_id))
        await self._db.commit()
        return bool(cursor.rowcount)

    async def claim_legacy_data(self, user_id: str, legacy_uids: list[str]) -> None:
        await self._db.execute(
            "UPDATE nfl_placed_bets SET user_id = ? WHERE user_id = ''", (user_id,))
        for old in legacy_uids:
            await self._db.execute(
                "UPDATE bets SET user_id = ? WHERE user_id = ? AND bet_id "
                "NOT IN (SELECT bet_id FROM bets WHERE user_id = ?)",
                (user_id, old, user_id))
            await self._db.execute(
                "UPDATE sync_state SET user_id = ? WHERE user_id = ? AND key "
                "NOT IN (SELECT key FROM sync_state WHERE user_id = ?)",
                (user_id, old, user_id))
            await self._db.execute(
                "UPDATE bankroll_log SET user_id = ? WHERE user_id = ?", (user_id, old))
        await self._db.commit()

    async def settle_nfl_placed_bet(self, bet_id, result, legs_won, legs_settled,
                                    settled_decimal) -> None:
        await self._db.execute(
            """UPDATE nfl_placed_bets SET result = ?, legs_won = ?, legs_settled = ?,
                   settled_decimal = ?, resolved_at = datetime('now')
               WHERE id = ?""",
            (result, legs_won, legs_settled, settled_decimal, bet_id))
        await self._db.commit()

    async def update_nfl_card_legs(self, season: int, week: int,
                                   legs: str) -> bool:
        cursor = await self._db.execute(
            "UPDATE nfl_cards SET legs = ? "
            "WHERE season = ? AND week = ? AND result IS NULL",
            (legs, season, week),
        )
        await self._db.commit()
        return bool(cursor.rowcount)

    async def insert_parlay(self, row: dict) -> bool:
        cursor = await self._db.execute(
            """INSERT INTO model_parlays (
                pick_date, legs, leg_count, american, decimal_odds, model_p
            ) VALUES (
                :pick_date, :legs, :leg_count, :american, :decimal_odds, :model_p
            ) ON CONFLICT(pick_date) DO NOTHING""",
            row,
        )
        await self._db.commit()
        return bool(cursor.rowcount)

    async def get_parlay(self, pick_date: str):
        cursor = await self._db.execute(
            f"SELECT {PARLAY_COLUMNS} FROM model_parlays WHERE pick_date = ?",
            (pick_date,),
        )
        r = await cursor.fetchone()
        return dict(r) if r else None

    async def list_parlays(self, since=None, limit: int = 400) -> list[dict]:
        sql = f"SELECT {PARLAY_COLUMNS} FROM model_parlays"
        args: list = []
        if since:
            sql += " WHERE pick_date >= ?"
            args.append(since)
        sql += " ORDER BY pick_date DESC LIMIT ?"
        args.append(limit)
        cursor = await self._db.execute(sql, args)
        return [dict(r) for r in await cursor.fetchall()]

    async def settle_parlay(
        self, pick_date: str, result: str, legs_won: int, legs_settled: int
    ) -> None:
        await self._db.execute(
            """UPDATE model_parlays
               SET result = ?, legs_won = ?, legs_settled = ?,
                   resolved_at = datetime('now')
             WHERE pick_date = ?""",
            (result, legs_won, legs_settled, pick_date),
        )
        await self._db.commit()

    async def set_parlay_legs(self, pick_date: str, legs: str) -> None:
        await self._db.execute(
            "UPDATE model_parlays SET legs = ? WHERE pick_date = ?", (legs, pick_date))
        await self._db.commit()

    async def delete_picks(
        self, screen: str, pick_date: str, unresolved_only: bool = True
    ) -> int:
        sql = "DELETE FROM model_picks WHERE screen = ? AND pick_date = ?"
        if unresolved_only:
            sql += " AND result IS NULL"
        cursor = await self._db.execute(sql, (screen, pick_date))
        await self._db.commit()
        return cursor.rowcount

    async def list_picks(
        self,
        screen: str,
        since: Optional[str] = None,
        until: Optional[str] = None,
        unresolved_only: bool = False,
        include_metrics: bool = False,
    ) -> list[dict]:
        conditions = ["screen = ?"]
        params: list = [screen]
        if since:
            conditions.append("pick_date >= ?")
            params.append(since)
        if until:
            conditions.append("pick_date <= ?")
            params.append(until)
        if unresolved_only:
            conditions.append("result IS NULL")
        cols = "*" if include_metrics else PICK_COLUMNS
        cursor = await self._db.execute(
            f"SELECT {cols} FROM model_picks WHERE {' AND '.join(conditions)} "
            "ORDER BY pick_date DESC, rank ASC",
            params,
        )
        return [dict(row) for row in await cursor.fetchall()]

    async def record_screen_run(self, screen: str, pick_date: str, picks: int) -> None:
        await self._db.execute(
            """INSERT INTO screen_runs (screen, pick_date, picks)
               VALUES (?, ?, ?)
               ON CONFLICT (screen, pick_date)
               DO UPDATE SET picks = excluded.picks, ran_at = datetime('now')""",
            (screen, pick_date, picks),
        )
        await self._db.commit()

    async def screened_dates(self, screen: str) -> set[str]:
        cursor = await self._db.execute(
            """SELECT pick_date FROM screen_runs WHERE screen = ?
               UNION
               SELECT DISTINCT pick_date FROM model_picks WHERE screen = ?""",
            (screen, screen),
        )
        return {row[0] for row in await cursor.fetchall()}

    async def update_pick_results(
        self, screen: str, pick_date: str, results: list[dict]
    ) -> int:
        updated = 0
        for r in results:
            cursor = await self._db.execute(
                "UPDATE model_picks SET result = ?, hr_actual = ?, hits_actual = ?, "
                "pa_actual = ?, resolved_at = datetime('now') "
                "WHERE screen = ? AND pick_date = ? AND batter_id = ?",
                (
                    r["result"], r.get("hr_actual"), r.get("hits_actual"),
                    r.get("pa_actual"), screen, pick_date, r["batter_id"],
                ),
            )
            updated += cursor.rowcount
        await self._db.commit()
        return updated

    def _build_filters(self, **kwargs) -> tuple[list[str], list]:
        conditions, params = [], []
        for key in ("status", "league", "sportsbook", "bet_type", "sport"):
            if kwargs.get(key):
                conditions.append(f"{key} = ?")
                params.append(kwargs[key])
        if kwargs.get("since"):
            conditions.append("time_placed >= ?")
            params.append(kwargs["since"])
        if kwargs.get("until"):
            conditions.append("time_placed <= ?")
            params.append(kwargs["until"])
        return conditions, params
