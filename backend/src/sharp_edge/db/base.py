"""Abstract database interface — implemented by SQLite and PostgreSQL backends.

Every method that touches user-owned data takes `user_id` so visitors are
isolated from one another. The session cookie carries the uid; routes pull
it via the get_uid dependency.
"""

from abc import ABC, abstractmethod
from typing import Optional

PARLAY_COLUMNS = (
    "pick_date, legs, leg_count, american, decimal_odds, model_p, "
    "created_at, result, legs_won, legs_settled, resolved_at"
)

# Every nfl_picks column except `metrics`, mirroring PICK_COLUMNS.
# `metrics` is included, unlike PICK_COLUMNS on the baseball side. It carries
# the context a post-mortem needs — and role_conflict, which the track record
# splits on, so it has to come back with the row.
NFL_PICK_COLUMNS = (
    "season, week, player_key, market, player, player_id, position, team, "
    "event, kickoff, line, side, fd_odds, model_p, edge_pts, residual, "
    "projection, adjusted, metrics, source, result, actual, created_at, resolved_at, "
    # The bet as first seen, frozen on insert and never updated, against the
    # bet as locked in the columns above. See nfl/card.LOCK_LEAD.
    "lock_at, open_line, open_side, open_odds, open_adjusted, open_edge_pts, "
    "open_result"
)

def iso_utc(when) -> str:
    """A UTC timestamp as a fixed-width ISO string.

    SQLite has no timestamp type, so ``lock_at`` is stored as text and compared
    as text. That is only correct if both sides of the comparison are written
    the same way, so every one of them goes through here: same offset, no
    microseconds, so lexicographic order is chronological order.
    """
    return when.replace(microsecond=0).isoformat()


#: Added after nfl_picks shipped, so they need an ALTER on an existing table
#: as well as a place in the CREATE. Kept here because both backends apply the
#: same list and a column added to one and not the other is a silent divergence
#: that only shows up as a missing key in the API response.
NFL_PICK_ADDED_COLUMNS = [
    ("lock_at", "TIMESTAMPTZ", "TEXT"),
    ("open_line", "DOUBLE PRECISION", "REAL"),
    ("open_side", "TEXT", "TEXT"),
    ("open_odds", "INTEGER", "INTEGER"),
    ("open_adjusted", "DOUBLE PRECISION", "REAL"),
    ("open_edge_pts", "DOUBLE PRECISION", "REAL"),
    ("open_result", "TEXT", "TEXT"),
]

# Same idea for nfl_game_predictions. ``sim`` is the gamesim run recorded with
# the prediction — FanDuel's prices at the time, the moneyline picks and the
# model's leans — so they can be graded at the prices they were made against.
NFL_GAME_ADDED_COLUMNS = [
    ("sim", "JSONB", "TEXT"),
]

NFL_SNAPSHOT_COLUMNS = (
    "season, week, market, taken_at, rows, signal_over, signal_under, "
    "suggested_over, suggested_under, residual_p10, residual_p50, "
    "residual_p90, fit_slope, prob_offset"
)

# The alt-line parlays (nfl/altparlay.py): one row per week per kind.
NFL_ALT_PARLAY_COLUMNS = (
    "season, week, kind, legs, leg_count, american, decimal_odds, model_p, "
    "stake, frozen, created_at, result, legs_won, legs_settled, "
    "settled_decimal, resolved_at"
)

# Bets a user actually placed (POST /nfl/placed): the ticket as it was on
# screen when the FanDuel link was opened, never rebuilt afterwards.
NFL_PLACED_COLUMNS = (
    "id, season, week, label, source, legs, leg_count, american, decimal_odds, "
    "model_p, stake, placed_at, result, legs_won, legs_settled, settled_decimal, "
    "resolved_at"
)

# Paper tickets (nfl/tracking.record_paper): every parlay strategy as the board
# presented it, one row per strategy per day, graded but never bet.
NFL_PAPER_COLUMNS = (
    "season, week, strategy, day, legs, leg_count, american, decimal_odds, "
    "model_p, stake, captured_at, result, legs_won, legs_settled, "
    "settled_decimal, resolved_at"
)

NFL_CARD_COLUMNS = (
    "season, week, legs, leg_count, american, decimal_odds, model_p, "
    "created_at, result, legs_won, legs_settled, resolved_at"
)

# Every NFL main line on the board, whatever we thought of it: the opening quote
# and the latest before kickoff. nfl_picks holds only what was suggested, which
# cannot say how the shrink factors do on the rest.
NFL_LINES_SCHEMA = """CREATE TABLE IF NOT EXISTS nfl_lines (
    season INTEGER NOT NULL, week INTEGER NOT NULL,
    player_key TEXT NOT NULL, market TEXT NOT NULL,
    player TEXT, player_id TEXT, team TEXT, kickoff TEXT NOT NULL,
    open_line DOUBLE PRECISION, open_over INTEGER, open_under INTEGER,
    line DOUBLE PRECISION NOT NULL, over_odds INTEGER, under_odds INTEGER,
    projection DOUBLE PRECISION, adjusted DOUBLE PRECISION, seen_at TEXT NOT NULL,
    PRIMARY KEY (season, week, player_key, market)
)"""
NFL_LINE_COLUMNS = (
    "season", "week", "player_key", "market", "player", "player_id", "team",
    "kickoff", "open_line", "open_over", "open_under", "line", "over_odds",
    "under_odds", "projection", "adjusted", "seen_at")


def nfl_lines_upsert_sql(mark) -> str:
    """Opening quote written once, the rest until kickoff. ``seen_at`` is the
    current time, so it doubles as the test for that."""
    cols = NFL_LINE_COLUMNS
    sets = ", ".join(f"{c} = excluded.{c}" for c in cols[4:] if not c.startswith("open_"))
    return (f"INSERT INTO nfl_lines ({', '.join(cols)}) "
            f"VALUES ({', '.join(mark(i + 1) for i in range(len(cols)))}) "
            f"ON CONFLICT (season, week, player_key, market) DO UPDATE SET {sets} "
            "WHERE nfl_lines.kickoff > excluded.seen_at")


#: A Pikkit CSV row for a bet the book's own sync also brought in. The two have
#: different ids, so nothing else would stop it counting twice. Same book,
#: stake and price, placed within two minutes.
_DUPLICATE_IMPORT = """DELETE FROM bets WHERE user_id = {u} AND source = 'pikkit'
    AND EXISTS (SELECT 1 FROM bets s WHERE s.user_id = bets.user_id
        AND s.source <> 'pikkit'
        AND lower(substr(s.sportsbook, 1, 6)) = lower(substr(bets.sportsbook, 1, 6))
        AND abs(s.stake - bets.stake) < 0.005
        AND abs(coalesce(s.odds, 0) - coalesce(bets.odds, 0)) < 0.02
        AND abs({gap}) < 120)"""


# Every NBA player line FanDuel posted, picked or not (nba/tracking.py). The
# line_* columns are the latest seen before tip-off, so once the game starts
# they are the close; pick_* is the bet as first recommended and never moves.
# Dates are TEXT in both backends, written through iso_utc.
NBA_LINE_FIELDS = (
    ("pick_date", "TEXT NOT NULL"), ("player_key", "TEXT NOT NULL"),
    ("market", "TEXT NOT NULL"), ("player", "TEXT"), ("player_id", "TEXT"),
    ("team", "TEXT"), ("event", "TEXT"), ("tipoff", "TEXT NOT NULL"),
    ("open_line", "DOUBLE PRECISION"), ("open_over", "INTEGER"),
    ("open_under", "INTEGER"), ("line", "DOUBLE PRECISION NOT NULL"),
    ("over_odds", "INTEGER"), ("under_odds", "INTEGER"),
    ("projection", "DOUBLE PRECISION"), ("p_model", "DOUBLE PRECISION"),
    ("p_adj", "DOUBLE PRECISION"),
    ("p_market", "DOUBLE PRECISION"), ("pick_side", "TEXT"),
    ("pick_line", "DOUBLE PRECISION"), ("pick_odds", "INTEGER"),
    ("pick_p", "DOUBLE PRECISION"), ("pick_edge", "DOUBLE PRECISION"),
    ("picked_at", "TEXT"), ("on_card", "INTEGER NOT NULL DEFAULT 0"),
    ("actual", "DOUBLE PRECISION"), ("result", "TEXT"), ("settled_at", "TEXT"),
)
NBA_LINES_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS nba_lines (\n    "
    + ",\n    ".join(f"{n} {t}" for n, t in NBA_LINE_FIELDS)
    + ",\n    PRIMARY KEY (pick_date, player_key, market)\n)"
)
NBA_LINE_COLUMNS = ", ".join(n for n, _ in NBA_LINE_FIELDS)
#: What a board writes: everything up to picked_at.
NBA_WRITE_COLUMNS = tuple(n for n, _ in NBA_LINE_FIELDS[:24])
_NBA_ONCE = ("open_line", "open_over", "open_under", "pick_side", "pick_line",
             "pick_odds", "pick_p", "pick_edge", "picked_at")


def nba_upsert_sql(mark) -> str:
    """The upsert both backends run. ``mark(i)`` is the i-th placeholder; the
    one after the last column is the current time.

    The open_* columns are written once. The pick_* columns are too, as a
    group: the pick is whatever was recommended first, so its price can be
    compared with the close."""
    cols = NBA_WRITE_COLUMNS
    sets = []
    for c in cols[3:]:
        if c.startswith("open_"):
            continue
        if c in _NBA_ONCE:
            sets.append(f"{c} = CASE WHEN nba_lines.picked_at IS NULL "
                        f"THEN excluded.{c} ELSE nba_lines.{c} END")
        else:
            sets.append(f"{c} = excluded.{c}")
    return (f"INSERT INTO nba_lines ({', '.join(cols)}) "
            f"VALUES ({', '.join(mark(i + 1) for i in range(len(cols)))}) "
            f"ON CONFLICT (pick_date, player_key, market) DO UPDATE SET {', '.join(sets)} "
            f"WHERE nba_lines.settled_at IS NULL "
            f"AND nba_lines.tipoff > {mark(len(cols) + 1)}")


# Every model_picks column except `metrics` — see BetDatabase.list_picks.
PICK_COLUMNS = (
    "screen, pick_date, batter_id, batter, team, pitcher_id, opposing_pitcher, "
    "venue, score, rank, tags, source, result, hr_actual, hits_actual, "
    "pa_actual, created_at, resolved_at"
)


class BetDatabase(ABC):
    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def upsert_bet(self, user_id: str, bet: dict) -> None: ...

    @abstractmethod
    async def upsert_bets(self, user_id: str, bets: list[dict]) -> int: ...

    @abstractmethod
    async def query_bets(
        self,
        user_id: str,
        status: Optional[str] = None,
        league: Optional[str] = None,
        sportsbook: Optional[str] = None,
        bet_type: Optional[str] = None,
        sport: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict]: ...

    @abstractmethod
    async def get_summary_stats(
        self,
        user_id: str,
        league: Optional[str] = None,
        sportsbook: Optional[str] = None,
        bet_type: Optional[str] = None,
        since: Optional[str] = None,
    ) -> dict: ...

    @abstractmethod
    async def get_breakdown(
        self,
        user_id: str,
        group_by: str = "league",
        since: Optional[str] = None,
    ) -> list[dict]: ...

    @abstractmethod
    async def get_calendar_data(
        self,
        user_id: str,
        since: Optional[str] = None,
        until: Optional[str] = None,
        by_book: bool = False,
    ) -> list[dict]: ...

    @abstractmethod
    async def get_sync_state(self, user_id: str, key: str) -> Optional[str]: ...

    @abstractmethod
    async def set_sync_state(self, user_id: str, key: str, value: str) -> None: ...

    @abstractmethod
    async def list_sync_state(self, key: str) -> list[tuple[str, str]]:
        """``(user_id, value)`` for every user with a non-empty ``key``."""

    @abstractmethod
    async def import_pikkit_csv(self, user_id: str, csv_path: str) -> int: ...

    @abstractmethod
    async def drop_duplicate_imports(self, user_id: str) -> int:
        """Remove this user's CSV rows that a book sync also brought in.

        Two real bets on the same thing at different books both stay: that is
        two stakes and two results."""

    @abstractmethod
    async def upsert_nfl_lines(self, rows: list[dict]) -> None: ...

    @abstractmethod
    async def list_nfl_lines(self, season: int, week: Optional[int] = None) -> list[dict]: ...

    # ------------------------------------------------------------------
    # Model pick tracking — daily screen picks vs actual outcomes.
    # Not user-scoped: the screens are public data, so the track record is
    # shared. pick_date is an ISO "YYYY-MM-DD" string in and out.
    # ------------------------------------------------------------------

    @abstractmethod
    async def insert_picks(self, rows: list[dict]) -> int:
        """Insert pick rows, skipping any (screen, pick_date, batter_id)
        already present so re-runs never clobber an existing record or its
        resolved outcome. Returns the number actually inserted."""

    @abstractmethod
    async def list_picks(
        self,
        screen: str,
        since: Optional[str] = None,
        until: Optional[str] = None,
        unresolved_only: bool = False,
        include_metrics: bool = False,
    ) -> list[dict]:
        """Picks for a screen, newest first. ``metrics`` is a per-pick JSON
        blob that nothing in the app reads back — it's kept for later model
        analysis — so it is omitted unless asked for; over a full season it
        dominates the row size."""

    @abstractmethod
    async def record_screen_run(self, screen: str, pick_date: str, picks: int) -> None:
        """Mark a (screen, date) as screened, whatever it produced.

        Days that yield no picks — the pre-season window, off-days, the
        All-Star break, a slate that filtered to nothing — write no
        model_picks rows. Without a marker of its own, a catch-up sees those
        days as missing on every restart and re-screens them forever."""

    @abstractmethod
    async def screened_dates(self, screen: str) -> set[str]:
        """Dates a catch-up can skip: everything record_screen_run has
        logged, plus any date that already has picks — history written
        before the runs table existed still counts as done."""

    @abstractmethod
    async def update_pick_results(
        self, screen: str, pick_date: str, results: list[dict]
    ) -> int:
        """Settle picks for one date. Each result dict carries batter_id,
        result ('WIN'/'LOSS'/'VOID'), hr_actual, hits_actual, pa_actual.
        Returns the number of rows updated."""

    @abstractmethod
    # ------------------------------------------------------------------
    # The day's card, frozen.
    #
    # A parlay is one row per day, not one per leg, because it settles as one
    # thing: every leg wins or the ticket is dead. Keyed on pick_date so the
    # first write of the day sticks — the card has to be a record of what was
    # recommended before first pitch, and the live board stops being able to
    # show that within hours, as FanDuel pulls the market on every game that
    # starts. Re-deriving it at 4pm yields whoever is left, which is not the
    # same bet and never was.
    # ------------------------------------------------------------------

    @abstractmethod
    async def insert_parlay(self, row: dict) -> bool:
        """Freeze one day's card. Returns False if the day already has one."""

    @abstractmethod
    async def get_parlay(self, pick_date: str) -> Optional[dict]: ...

    @abstractmethod
    async def list_parlays(
        self, since: Optional[str] = None, limit: int = 400
    ) -> list[dict]: ...

    @abstractmethod
    async def settle_parlay(
        self, pick_date: str, result: str, legs_won: int, legs_settled: int
    ) -> None: ...

    @abstractmethod
    async def set_parlay_legs(self, pick_date: str, legs: str) -> None:
        """Rewrite a card's legs (JSON). Only for adding closing prices: what was
        picked, and the price it was picked at, stay as frozen."""

    # ------------------------------------------------------------------
    # NFL props.
    #
    # A separate table from model_picks rather than a widened one: a baseball
    # pick is (batter, pitcher, date) and settles on hits, an NFL prop is
    # (player, market, line, side) and settles on a stat crossing a number.
    # Forcing both through one schema would leave half the columns null on
    # every row and make neither query readable.
    # ------------------------------------------------------------------

    @abstractmethod
    async def upsert_nfl_picks(self, rows: list[dict]) -> int:
        """Write this week's picks. Existing unresolved rows are replaced so a
        re-run before kickoff can revise them; settled rows are never touched."""

    @abstractmethod
    async def list_nfl_picks(
        self, season: Optional[int] = None, week: Optional[int] = None,
        result: Optional[str] = None, limit: int = 2000,
    ) -> list[dict]: ...

    @abstractmethod
    async def settle_nfl_pick(
        self, season: int, week: int, player_key: str, market: str,
        result: str, actual: Optional[float],
    ) -> None: ...

    @abstractmethod
    async def delete_nfl_pick(
        self, season: int, week: int, player_key: str, market: str,
    ) -> int:
        """Remove one pick. Returns the number of rows deleted.

        Deliberately keyed on the full primary key rather than taking a filter:
        the only sanctioned use is removing a row that should never have been
        written, and the caller has to name each one.
        """

    @abstractmethod
    async def upsert_nfl_game_predictions(self, rows: list[dict]) -> int:
        """Record this week's game predictions, revising while unresolved.

        Keyed on the fixture, so re-running the board before kickoff refines
        the number rather than stacking rows. A prediction that already has a
        score attached is never rewritten.
        """

    @abstractmethod
    async def list_nfl_game_predictions(
        self, season: Optional[int] = None, week: Optional[int] = None,
    ) -> list[dict]: ...

    @abstractmethod
    async def settle_nfl_game(
        self, season: int, week: int, home_team: str, away_team: str,
        home_score: int, away_score: int,
    ) -> None: ...

    @abstractmethod
    async def upsert_nfl_snapshot(self, row: dict) -> None:
        """One row per (season, week, market): the shape of the whole board.

        Picks record what we bet; this records what we were choosing from. The
        over/under tilt cannot be diagnosed from the picks alone — you need to
        know whether the residuals were skewed before the threshold, or the
        threshold made them so. Overwrites within a week, so the last board
        before kickoff is the one kept."""

    @abstractmethod
    async def list_nfl_snapshots(
        self, season: Optional[int] = None, week: Optional[int] = None
    ) -> list[dict]: ...

    @abstractmethod
    async def insert_nfl_card(self, row: dict) -> bool:
        """Freeze one week's card. Returns False if the week already has one."""

    @abstractmethod
    async def get_nfl_card(self, season: int, week: int) -> Optional[dict]: ...

    @abstractmethod
    async def list_nfl_cards(
        self, season: Optional[int] = None, limit: int = 100
    ) -> list[dict]: ...

    @abstractmethod
    async def settle_nfl_card(
        self, season: int, week: int, result: str, legs_won: int, legs_settled: int
    ) -> None: ...

    @abstractmethod
    async def update_nfl_card_legs(
        self, season: int, week: int, legs: str
    ) -> bool:
        """Replace an unsettled card's frozen legs. Returns False if it settled.

        The one sanctioned write to a frozen card, and it exists for exactly
        one job: filling in FanDuel ids on cards frozen before the leg rows
        carried them, so a parlay already on record can still be reopened on
        the book. The WHERE clause refusing a settled row is what keeps it from
        becoming a general-purpose rewrite — see nfl.tracking._repair_card_ids
        for the caller, which changes nothing but the ids."""

    @abstractmethod
    async def upsert_nfl_alt_parlay(self, row: dict) -> bool:
        """Write this week's ``kind`` parlay unless it is frozen or settled.

        Rebuilt with the board until its first leg locks; after that the
        caller freezes it and this refuses to touch it."""

    @abstractmethod
    async def freeze_nfl_alt_parlay(self, season: int, week: int, kind: str) -> None: ...

    @abstractmethod
    async def delete_nfl_alt_parlay(self, season: int, week: int, kind: str) -> bool:
        """Drop an unfrozen parlay the board can no longer build."""

    @abstractmethod
    async def list_nfl_alt_parlays(
        self, season: Optional[int] = None, week: Optional[int] = None
    ) -> list[dict]: ...

    @abstractmethod
    async def settle_nfl_alt_parlay(
        self, season: int, week: int, kind: str, result: str,
        legs_won: int, legs_settled: int, settled_decimal: Optional[float]
    ) -> None: ...

    @abstractmethod
    async def upsert_nfl_alt_prices(self, rows: list[dict]) -> int:
        """Record every priced alt rung: opening price on insert, latest after.

        Alt ladders cannot be fetched after the fact, so this is the archive the
        leg rules will eventually be backtested on in units."""

    @abstractmethod
    async def list_nfl_alt_prices(
        self, season: int, week: Optional[int] = None
    ) -> list[dict]:
        """The archived rungs, for a season or one week of it."""

    @abstractmethod
    async def upsert_nfl_paper_ticket(self, row: dict) -> bool:
        """Write a strategy's ticket for one day unless that day's is settled.

        The caller refuses once any stored leg has locked; this refuses a
        settled row."""

    @abstractmethod
    async def list_nfl_paper_tickets(
        self, season: Optional[int] = None, week: Optional[int] = None
    ) -> list[dict]: ...

    @abstractmethod
    async def settle_nfl_paper_ticket(
        self, season: int, week: int, strategy: str, day: str, result: str,
        legs_won: int, legs_settled: int, settled_decimal: Optional[float],
        legs: str
    ) -> None:
        """Settle a day's ticket, with ``legs`` rewritten to carry each leg's
        own result."""

    @abstractmethod
    async def insert_nfl_placed_bet(self, user_id: str, row: dict) -> int:
        """Record a placed bet. Returns its id."""

    @abstractmethod
    async def list_nfl_placed_bets(
        self, season: Optional[int] = None, week: Optional[int] = None,
        user_id: Optional[str] = None
    ) -> list[dict]:
        """Placed bets, one user's when ``user_id`` is given.

        Leaving it out returns everyone's, which is for settlement only."""

    @abstractmethod
    async def delete_nfl_placed_bet(self, user_id: str, bet_id: int) -> bool:
        """Undo a placement. Refuses a settled bet."""

    @abstractmethod
    async def update_nfl_placed_stake(self, user_id: str, bet_id: int, stake: float) -> bool:
        """Correct the stake on an unsettled bet."""

    @abstractmethod
    async def claim_legacy_data(self, user_id: str, legacy_uids: list[str]) -> None:
        """Move data recorded before accounts existed onto ``user_id``.

        Takes placed bets that have no owner, and the bets, bankroll and sync
        state under each legacy uid. Where the account already has a row (the
        same bet synced from two browsers) its own stands and the legacy copy
        stays where it was. Safe to repeat."""

    @abstractmethod
    async def settle_nfl_placed_bet(
        self, bet_id: int, result: str, legs_won: int, legs_settled: int,
        settled_decimal: Optional[float]
    ) -> None: ...

    # ------------------------------------------------------------------
    # NBA player lines (nba/tracking.py). Shared, like the other boards.
    # ------------------------------------------------------------------

    @abstractmethod
    async def upsert_nba_lines(self, rows: list[dict], now: str) -> None:
        """Record a board. A row whose game has started, or that has settled,
        is left alone; see ``nba_upsert_sql`` for what is written once."""

    @abstractmethod
    async def list_nba_lines(
        self, since: Optional[str] = None, until: Optional[str] = None,
        picks_only: bool = False, unsettled_only: bool = False,
    ) -> list[dict]: ...

    @abstractmethod
    async def set_nba_card(self, pick_date: str, legs: list[tuple[str, str]]) -> bool:
        """Mark ``(player_key, market)`` picks as the day's parlay. Returns
        False, changing nothing, if the day already has one."""

    @abstractmethod
    async def settle_nba_lines(self, rows: list[dict], now: str) -> None:
        """Write ``actual`` and ``result`` for rows carrying their key."""

    @abstractmethod
    async def delete_picks(
        self, screen: str, pick_date: str, unresolved_only: bool = True
    ) -> int:
        """Delete a (screen, date)'s picks so a fresh set can replace them —
        used when an intra-day re-screen supersedes the morning's slate (e.g. a
        probable pitcher was swapped). Defaults to unresolved_only so a settled
        outcome is never destroyed; today's picks are always unresolved.
        Returns the number of rows deleted."""
