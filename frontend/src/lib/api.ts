import type { Me, Stats, BreakdownRow, CalendarDay, ChatMessage, AuthStatus, InsightsResponse, BatterScreen, HomerScreen, TrackRecord, ParlayRecord, NflScreen, NflTrackRecord, NflGameRecord, NflRecommendations, NflPlacedRecord, NflPaperRecord, NflPlaceRequest, BookInfo, BookQuote, PickPrices, NbaScreen, NbaTrackRecord, GameLines } from './types';

const BASE = (import.meta.env.VITE_API_BASE as string) || 'http://localhost:8000';

export class ApiError extends Error {
  status: number;
  retryAfter?: number;
  body?: unknown;
  constructor(status: number, message: string, retryAfter?: number, body?: unknown) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
    this.body = body;
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...init?.headers },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText);
    let body: unknown;
    try { body = JSON.parse(text); } catch { body = text; }
    const retryHeader = res.headers.get('Retry-After');
    const retryAfter = retryHeader ? parseInt(retryHeader, 10) : undefined;
    // The server's own sentence when it sent one, not the JSON around it.
    const detail = (body as { detail?: unknown } | null)?.detail;
    const message = typeof detail === 'string' ? detail : `${res.status}: ${text}`;
    throw new ApiError(res.status, message, retryAfter, body);
  }
  return res.json() as Promise<T>;
}

// --- Account ---

export function getMe(): Promise<Me> {
  return req<Me>('/me');
}

export function signOut(): Promise<{ status: string }> {
  return req('/signout', { method: 'POST' });
}

/** A page to navigate to, not fetch: it redirects to Google and back. */
export function googleLoginUrl(next: string): string {
  return `${BASE}/auth/google/login?next=${encodeURIComponent(next)}`;
}

// --- Stats & analysis ---

export function getStats(params: Record<string, string> = {}): Promise<Stats> {
  const qs = new URLSearchParams(params).toString();
  return req<Stats>(`/bets/stats${qs ? `?${qs}` : ''}`);
}

export function getBreakdown(
  groupBy: 'league' | 'sportsbook' | 'bet_type' | 'sport',
  since?: string,
): Promise<BreakdownRow[]> {
  const qs = since ? `?since=${since}` : '';
  return req<BreakdownRow[]>(`/bets/breakdown/${groupBy}${qs}`);
}

export function getCalendar(since?: string, until?: string, byBook = false): Promise<CalendarDay[]> {
  const p = new URLSearchParams();
  if (since) p.set('since', since);
  if (until) p.set('until', until);
  if (byBook) p.set('by_book', 'true');
  const qs = p.toString();
  return req<CalendarDay[]>(`/bets/calendar${qs ? `?${qs}` : ''}`);
}

export function getInsights(params: Record<string, string> = {}): Promise<InsightsResponse> {
  const qs = new URLSearchParams(params).toString();
  return req<InsightsResponse>(`/bets/insights${qs ? `?${qs}` : ''}`);
}

export function getBatterScreen(params: Record<string, string> = {}): Promise<BatterScreen> {
  const qs = new URLSearchParams(params).toString();
  return req<BatterScreen>(`/batters/screen${qs ? `?${qs}` : ''}`);
}

export interface BatterScreenStatus {
  available: boolean;
  warming?: boolean;
  has_cache?: boolean;
  cached_date?: string | null;
  elapsed_seconds?: number | null;
  last_error?: string | null;
}

export function getBatterScreenStatus(): Promise<BatterScreenStatus> {
  return req<BatterScreenStatus>('/batters/screen/status');
}

export function getHomerScreen(params: Record<string, string> = {}): Promise<HomerScreen> {
  const qs = new URLSearchParams(params).toString();
  return req<HomerScreen>(`/homers/screen${qs ? `?${qs}` : ''}`);
}

export function getHomerScreenStatus(): Promise<BatterScreenStatus> {
  return req<BatterScreenStatus>('/homers/screen/status');
}

export function getParlayRecord(since?: string): Promise<ParlayRecord> {
  const p = new URLSearchParams();
  if (since) p.set('since', since);
  return req<ParlayRecord>(`/picks/parlay-record${p.toString() ? `?${p}` : ''}`);
}

export function getTrackRecord(screen: 'hr' | 'batter', since?: string): Promise<TrackRecord> {
  const p = new URLSearchParams({ screen });
  if (since) p.set('since', since);
  return req<TrackRecord>(`/picks/track-record?${p.toString()}`);
}

export interface BackfillStatus {
  running: boolean;
  start: string | null;
  end: string | null;
  current_date: string | null;
  days_done: number;
  days_total: number;
  picks_written: number;
  errors: string[];
  last_error: string | null;
  elapsed_seconds?: number;
}

export function startBackfill(start: string, end?: string): Promise<{ status: string }> {
  return req('/picks/backfill', {
    method: 'POST',
    body: JSON.stringify({ start, end, screens: ['hr', 'batter'] }),
  });
}

export function getBackfillStatus(): Promise<BackfillStatus> {
  return req<BackfillStatus>('/picks/backfill/status');
}

// --- Chat ---

export function sendChat(
  messages: ChatMessage[],
  apiKey: string,
  model = 'claude-sonnet-5',
): Promise<{ response: string; messages: ChatMessage[] }> {
  return req('/chat', {
    method: 'POST',
    body: JSON.stringify({ messages, api_key: apiKey, model }),
  });
}

/** Validate a pasted Anthropic key with a cheap round-trip before marking
 *  it connected. The key rides in the request body only — never stored
 *  server-side. */
export function verifyChatKey(apiKey: string): Promise<{ status: string }> {
  return req('/chat/verify', {
    method: 'POST',
    body: JSON.stringify({ api_key: apiKey }),
  });
}

// --- Auth ---

export function getAuthStatus(book = 'fanduel'): Promise<AuthStatus> {
  return req<AuthStatus>(`/auth/${book}/status`);
}

/** expiry_assumed: the countdown is a 1h default because FanDuel's token
 *  carried no exp claim. can_refresh: renewal survives a pod restart, since
 *  the password itself is never persisted. */
export interface SessionInfo {
  status: string;
  expires_in?: number;
  expiry_assumed?: boolean;
  can_refresh?: boolean;
}

/** Which books exist, what each can do, and whether you're signed in.
 *
 *  The settings panel is built from this rather than hard-coding FanDuel, so
 *  a book whose login isn't wired up yet renders as an honest "not available"
 *  instead of a form that can't work. */
export function getBooks(): Promise<{ books: BookInfo[]; default: string }> {
  return req('/books');
}

export function login(
  email: string,
  password: string,
  book = 'fanduel',
): Promise<SessionInfo & { status: 'ok' | 'mfa_required'; message?: string }> {
  return req(`/auth/${book}/login`, {
    method: 'POST',
    body: JSON.stringify({ email, password }),
  });
}

export function submitMfaCode(code: string, book = 'fanduel'): Promise<SessionInfo> {
  return req(`/auth/${book}/mfa`, {
    method: 'POST',
    body: JSON.stringify({ code }),
  });
}

export function logout(book = 'fanduel'): Promise<{ status: string }> {
  return req(`/auth/${book}/logout`, { method: 'POST' });
}

// --- Sync ---

export function syncBets(
  book = 'fanduel',
): Promise<{ status: string; book: string; bets_synced: number }> {
  return req(`/bets/sync?book=${encodeURIComponent(book)}`, { method: 'POST' });
}

/** Forget this book's session. Bets already pulled in stay. */
export function disconnectBook(book: string): Promise<unknown> {
  return req(`/auth/${encodeURIComponent(book)}/logout`, { method: 'POST' });
}

// --- Multi-book odds ---

/** Every book's price for a sport's props, through the aggregator.
 *
 *  This is the only route to DraftKings prices: its own board answers 403 at
 *  Akamai's edge, so nothing can read it directly. `force` skips the cache
 *  but not the quota floor. */
export function getOddsBooks(
  sport: 'mlb' | 'nfl' = 'mlb',
  force = false,
): Promise<{
  sport: string;
  books: string[];
  slate: Record<string, Record<string, Record<string, BookQuote & { player: string }>>>;
  age_seconds: number | null;
  error: string | null;
  quota: { quota_remaining?: number | null; events_fetched?: number; events_total?: number };
}> {
  const p = new URLSearchParams({ sport });
  if (force) p.set('force', 'true');
  return req(`/odds/books?${p.toString()}`);
}

export function importCsv(csvPath: string): Promise<{ status: string; bets_imported: number }> {
  return req('/bets/import', {
    method: 'POST',
    body: JSON.stringify({ csv_path: csvPath }),
  });
}

export function getNbaScreen(force = false): Promise<NbaScreen> {
  return req<NbaScreen>(`/nba/screen${force ? '?force=true' : ''}`);
}

export function getNbaTrackRecord(): Promise<NbaTrackRecord> {
  return req<NbaTrackRecord>('/nba/track-record');
}

/** Game lines at FanDuel and DraftKings side by side. */
export function getGameLines(sport: 'nba' | 'nfl'): Promise<GameLines> {
  return req<GameLines>(`/odds/games?sport=${sport}`);
}

/** Our current picks at every book, as last checked. Free to read. */
export function getPickPrices(sport: 'mlb' | 'nba' | 'nfl'): Promise<PickPrices> {
  return req<PickPrices>(`/odds/picks?sport=${sport}`);
}

/** Check them now. Owner only: it spends odds credits. */
export function checkPickPrices(sport: 'mlb' | 'nba' | 'nfl'): Promise<PickPrices> {
  return req<PickPrices>(`/odds/picks?sport=${sport}`, { method: 'POST' });
}

export function getNflScreen(force = false): Promise<NflScreen> {
  return req<NflScreen>(`/nfl/screen${force ? '?force=true' : ''}`);
}

export function getNflScreenStatus(): Promise<BatterScreenStatus & {
  season: number | null;
  week: number | null;
}> {
  return req('/nfl/screen/status');
}

export function getNflGameRecord(season?: number): Promise<NflGameRecord> {
  const qs = season ? `?season=${season}` : '';
  return req<NflGameRecord>(`/nfl/games/record${qs}`);
}

export function getNflTrackRecord(season?: number): Promise<NflTrackRecord> {
  const qs = season ? `?season=${season}` : '';
  return req<NflTrackRecord>(`/nfl/track-record${qs}`);
}

export function getNflRecommendations(season?: number): Promise<NflRecommendations> {
  const qs = season ? `?season=${season}` : '';
  return req<NflRecommendations>(`/nfl/recommendations${qs}`);
}

// --- Placed bets: what was actually bet, as it was on screen ---

export function getNflPlaced(season?: number): Promise<NflPlacedRecord> {
  const qs = season ? `?season=${season}` : '';
  return req<NflPlacedRecord>(`/nfl/placed${qs}`);
}

export function getNflPaper(season?: number): Promise<NflPaperRecord> {
  const qs = season ? `?season=${season}` : '';
  return req<NflPaperRecord>(`/nfl/paper${qs}`);
}

/** Record a placement. ``keepalive`` so it completes even when the click also
 *  navigates away to FanDuel. */
export function placeNflBet(bet: NflPlaceRequest): Promise<{ id: number }> {
  return req('/nfl/placed', { method: 'POST', body: JSON.stringify(bet), keepalive: true });
}

export function setNflPlacedStake(id: number, stake: number): Promise<unknown> {
  return req(`/nfl/placed/${id}`, { method: 'PATCH', body: JSON.stringify({ stake }) });
}

export function undoNflPlaced(id: number): Promise<unknown> {
  return req(`/nfl/placed/${id}`, { method: 'DELETE' });
}
