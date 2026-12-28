"""DraftKings bet history, read through the authenticated browser.

My Bets doesn't fetch bets over HTTP. The page opens a WebSocket to DraftKings'
gateway, authorised by a short-lived token it requests for itself, and asks for
bets as JSON-RPC (``InitializeBetsPageRequest``). So the sync opens My Bets in
the session the login established, waits for the page's own socket, and asks the
same question over it with the filter set to settled bets.

Going through the page rather than opening a socket here keeps the token, the
state-specific address and Akamai's cookies the page's business.

The message format isn't documented by DraftKings. It was taken from two public
projects that read the same socket, so field names are still tried across
variants, every raw bet is kept in ``raw_json``, and a sync that can't read the
bets fails with a message instead of reporting none.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

from . import browser as _browser
from .auth import DraftKingsAuthError

logger = logging.getLogger(__name__)

MY_BETS_URL = "https://sportsbook.draftkings.com/mybets"

# Requests worth noting when a sync fails.
_ACCOUNT_URL = re.compile(r"wager|jwt|token|auth|account|mybets", re.I)
_LOGGED_OUT = re.compile(r"^\s*(sign ?up or )?(log ?in|sign ?in)\s*$", re.I)
_LOGIN_URL = re.compile(r"draftkings\.com/(auth/)?(log-?in|sign-?in)", re.I)

_PAGE_SIZE = 100
_MAX_PAGES = 50

# Keeps a handle on the gateway socket the page opens. Installed before any of
# the page's own scripts run.
_KEEP_SOCKET = """
(() => {
  const Native = window.WebSocket;
  window.WebSocket = class extends Native {
    constructor(...args) {
      super(...args);
      const url = String(args[0]);
      if (url.includes('dkapis.com') || url.includes('jwt=')) window.__betsSocket = this;
    }
  };
})();
"""

# One request, resolved by the reply carrying the same id.
_ASK = """
([params, id, timeout]) => new Promise((resolve, reject) => {
  const ws = window.__betsSocket;
  const done = (fn, value) => {
    clearTimeout(timer); ws.removeEventListener('message', onMessage); fn(value);
  };
  const timer = setTimeout(() => done(reject, new Error('no reply')), timeout);
  const onMessage = (e) => {
    if (typeof e.data !== 'string') return;
    let msg; try { msg = JSON.parse(e.data); } catch { return; }
    if (msg.id === id) done(resolve, msg);
  };
  ws.addEventListener('message', onMessage);
  ws.send(JSON.stringify({jsonrpc: '2.0', method: 'InitializeBetsPageRequest', id, params}));
})
"""

_SETTLED_STATUSES = {
    "won": "SETTLED_WIN", "win": "SETTLED_WIN", "lost": "SETTLED_LOSS",
    "loss": "SETTLED_LOSS", "lose": "SETTLED_LOSS", "push": "VOID",
    "pushed": "VOID", "void": "VOID", "voided": "VOID", "cancelled": "VOID", "canceled": "VOID",
    "cashedout": "CASHED_OUT", "cashed_out": "CASHED_OUT",
    "open": "PLACED", "pending": "PLACED", "live": "PLACED",
}


#: The only sport ids seen written down. Others are left blank, not guessed.
_SPORTS = {"2": "Basketball", "8": "Ice Hockey"}


def _shape(value: Any, depth: int = 3) -> Any:
    """The keys of a payload without any of its values."""
    if isinstance(value, dict) and depth:
        return {"<id>" if any(c.isdigit() for c in k) else k: _shape(v, depth - 1)
                for k, v in list(value.items())[:40]}
    if isinstance(value, list):
        return [_shape(value[0], depth - 1)] if value and depth else []
    return type(value).__name__


class DraftKingsClient:
    """Reads bet history in the browser context the login produced."""

    def __init__(self, storage_state: Optional[dict] = None, auth=None,
                 session_key: str = "dk:sync"):
        self._storage = storage_state
        self._auth = auth
        self._session_key = session_key
        self._session = None
        self._trail: list[str] = []
        self._finished = False      # read the bets, or found itself signed out

    async def _open(self):
        if self._session is None:
            live = self._auth.live_session() if self._auth is not None else None
            logger.warning("draftkings: syncing in %s",
                           "the login's own browser" if live else "a new browser")
            self._session = live or await _browser.open_session(
                self._session_key, storage_state=self._storage
            )
            page = self._session.page
            await page.add_init_script(_KEEP_SOCKET)
            page.on("websocket", lambda ws: self._note("socket", ws.url))
            page.on("worker", lambda w: self._note("worker", w.url))
            page.on("response", self._on_response)
        return self._session

    def _on_response(self, response) -> None:
        if response.request.resource_type in ("fetch", "xhr", "document") and (
                response.status >= 400 or _ACCOUNT_URL.search(response.url.split("?")[0])):
            self._note(str(response.status), response.url)

    def _note(self, what: str, url: str) -> None:
        """Remember what the page did, for the log if the sync fails. The query
        string is where tokens travel and digits are where account ids do."""
        if len(self._trail) < 60:
            where = re.sub(r"\d{4,}", "#", (url or "").split("?")[0])[:140]
            entry = f"{what} {where}"
            if entry not in self._trail:
                self._trail.append(entry)

    async def fetch_all_settled_bets(self, max_pages: int = _MAX_PAGES) -> list[dict]:
        """Every settled bet on the account, newest first."""
        page = (await self._open()).page
        from ..config import settings

        await page.goto(
            MY_BETS_URL, wait_until="domcontentloaded",
            timeout=settings.draftkings_timeout_ms,
        )
        await self._wait_for_socket(page, settings.draftkings_timeout_ms)

        bets: dict[str, dict] = {}
        for n in range(max_pages):
            reply = await self._ask(page, skip=n * _PAGE_SIZE)
            rows = _bets_in(reply)
            fresh = [b for b in rows if _bet_id(b) not in bets]
            bets.update((_bet_id(b), b) for b in fresh)
            if n == 0:
                logger.warning("draftkings: first reply shape %s", _shape(reply, 6))
            # A short page is the last one; a repeated page means skip is ignored.
            if len(rows) < _PAGE_SIZE or not fresh:
                if rows and not fresh:
                    logger.warning("draftkings: page %d repeated earlier bets", n + 1)
                break
        logger.warning("draftkings: %d settled bets", len(bets))
        await self._keep_session(page)
        self._finished = True
        return list(bets.values())

    async def _wait_for_socket(self, page, timeout_ms: int) -> None:
        for n in range(timeout_ms // 500):
            if _LOGIN_URL.search(page.url or ""):
                self._signed_out()
                raise DraftKingsAuthError(
                    "DraftKings asked for a login again. Log in from Settings to "
                    "reconnect."
                )
            try:
                if await page.evaluate("window.__betsSocket?.readyState === 1"):
                    return
            except Exception:       # mid-navigation
                pass
            if n == 20:             # ten seconds in: it may be waiting to be asked
                await self._click_settled(page)
            await page.wait_for_timeout(500)
        labels = await self._labels(page)
        logger.warning("draftkings: no bets socket on %s; labels %s; trail %s",
                       (page.url or "").split("?")[0], labels, self._trail)
        if any(_LOGGED_OUT.match(t) for t in labels):
            self._signed_out()
            raise DraftKingsAuthError(
                "DraftKings no longer recognises the login. Log in again from Settings."
            )
        raise DraftKingsAuthError(
            "DraftKings' My Bets page didn't load your bets. Try the sync again; if "
            "it keeps happening, log in again."
        )

    async def _keep_session(self, page) -> None:
        """Hand the cookies back to the login. DraftKings renews them during a
        visit, and the ones we arrived with stop working once it has."""
        if self._auth is not None:
            self._auth.renewed(await page.context.storage_state())

    def _signed_out(self) -> None:
        self._finished = True
        if self._auth is not None:
            self._auth.signed_out()

    @staticmethod
    async def _click_settled(page) -> None:
        try:
            await page.get_by_text(re.compile(r"^\s*settled\s*$", re.I)).first.click(timeout=1500)
        except Exception:
            pass

    @staticmethod
    async def _labels(page) -> list[str]:
        """Button, tab and heading text, with every digit masked."""
        try:
            found = await page.evaluate(
                "[...document.querySelectorAll('button,[role=tab],h1,h2,a[href*=login]')]"
                ".map(e => (e.innerText || '').trim()).filter(Boolean).slice(0, 40)"
            )
        except Exception:
            return []
        return [re.sub(r"\d", "#", t)[:30] for t in found or [] if isinstance(t, str)]

    @staticmethod
    async def _ask(page, skip: int) -> dict:
        params = {
            "betsRequest": {
                "filter": {"status": "Settled"},
                "pagination": {"count": _PAGE_SIZE, "skip": skip},
            },
            "cashOut": {"information": False, "pullOperations": False},
            "locale": "en",
        }
        try:
            reply = await page.evaluate(_ASK, [params, f"sync-{skip}", 20000])
        except Exception as e:
            logger.warning("draftkings: bets request at %d failed: %s", skip, e)
            raise DraftKingsAuthError(
                "DraftKings didn't answer the request for your bets. Try again."
            ) from e
        if not isinstance(reply.get("result"), dict):
            logger.warning("draftkings: bets request refused: %s", _shape(reply, 4))
            raise DraftKingsAuthError("DraftKings refused the request for your bets.")
        return reply["result"]

    def normalize_bet(self, raw: dict) -> dict:
        """Map one DraftKings bet onto the canonical schema.

        Field names are tried across the variants DraftKings and community
        clients have used. Anything unmatched still reaches the database in
        ``raw_json``, so a wrong guess here costs a column rather than the row.
        """
        legs_raw = _first(raw, "legs", "selections", "outcomes", "picks") or []
        legs_info = []
        leagues, sports = set(), set()

        for leg in legs_raw if isinstance(legs_raw, list) else []:
            if not isinstance(leg, dict):
                continue
            event = leg.get("eventInfo") or {}
            league = _first({**event, **leg}, "league", "leagueName", "competition",
                            "competitionName", "sport", "leagueDisplayName",
                            "eventGroupName") or _SPORTS.get(
                                str(event.get("sportId")), "")
            info = {
                "event": _first({**event, **leg}, "event", "eventName",
                                "eventDescription", "gameName",
                                "eventDisplayName") or "",
                "market": _first(leg, "market", "marketName",
                                 "marketDescription", "marketDisplayName") or "",
                "selection": _first(leg, "selection", "selectionName",
                                    "outcomeName", "displayName",
                                    "selectionDisplayName") or "",
                "odds_american": _to_num(_first(leg, "americanOdds", "oddsAmerican",
                                                "displayOdds", "odds")),
                "result": str(_first(leg, "settlementStatus", "result", "status")
                              or ""),
                "competition": league,
            }
            legs_info.append(info)
            if league:
                mapped = self._map_league(str(league))
                sports.add(mapped["sport"])
                leagues.add(mapped["league"])

        stake = _to_num(_first(raw, "stake", "wagerAmount", "betAmount", "risk")) or 0.0
        status_raw = str(_first(raw, "settlementStatus", "result", "betStatus",
                                "status") or "")
        status = _SETTLED_STATUSES.get(
            status_raw.lower().replace(" ", "").replace("-", "_"),
            status_raw.upper(),
        )
        payout = _to_num(_first(raw, "returns", "payout", "returnAmount",
                                "winAmount", "totalPayout", "potentialReturn",
                                "potentialReturns"))
        profit = _profit(status, stake, payout)

        return {
            "bet_id": str(_first(raw, "betId", "id", "wagerId", "ticketId",
                                 "betReceiptId") or ""),
            "sportsbook": "DraftKings",
            "bet_type": _bet_type(raw, len(legs_info)),
            "status": status,
            "odds": _to_decimal(_first(raw, "americanOdds", "oddsAmerican",
                                       "displayOdds", "odds", "price")),
            "closing_line": None,
            "ev": None,
            "stake": float(stake),
            "profit": profit,
            "time_placed": _first(raw, "placementDate", "placedDate", "placedAt", "createdAt",
                                  "timePlaced", "datePlaced"),
            "time_settled": _first(raw, "settlementDate", "settledDate", "settledAt",
                                   "timeSettled", "dateSettled"),
            "sport": " | ".join(sorted(sports)) if sports else "",
            "league": " | ".join(sorted(leagues)) if leagues else "",
            "bet_info": " | ".join(
                f"{l['selection']} {l['market']} {l['event']}".strip()
                for l in legs_info
            ),
            "legs": json.dumps(legs_info),
            "leg_count": max(len(legs_info),
                             int(_to_num(raw.get("numberOfSelections")) or 0)),
            "tags": "",
            "source": "draftkings",
            "raw_json": json.dumps(raw, default=str),
        }

    @staticmethod
    def _map_league(name: str) -> dict:
        mapping = {
            "MLB": {"sport": "Baseball", "league": "MLB"},
            "NFL": {"sport": "American Football", "league": "NFL"},
            "NBA": {"sport": "Basketball", "league": "NBA"},
            "NHL": {"sport": "Ice Hockey", "league": "NHL"},
            "WNBA": {"sport": "Basketball", "league": "WNBA"},
            "NCAAF": {"sport": "American Football", "league": "NCAAFB"},
            "NCAAB": {"sport": "Basketball", "league": "NCAAM"},
        }
        key = name.strip().upper()
        for token, mapped in mapping.items():
            if token in key:
                return mapped
        return {"sport": name, "league": name}

    async def close(self) -> None:
        await _browser.close_session(self._session_key)
        # A sync that failed while signed in can be retried in the same browser,
        # which saves another login and code. The reaper has it otherwise.
        if self._auth is not None and self._finished:
            await self._auth.close_live()
        self._session = None


# --------------------------------------------------------------------------
# Payload walking
# --------------------------------------------------------------------------

def _bet_id(bet: dict) -> str:
    return str(_first(bet, "betId", "id", "wagerId", "ticketId", "betReceiptId") or "")


def _bets_in(result: dict) -> list[dict]:
    """The bets in one reply, each leg carrying the event it refers to.

    Events are listed once beside the bets and referenced by id, so they are
    copied onto the legs here: ``normalize_bet`` and ``raw_json`` see one bet at
    a time.
    """
    page = result.get("initial") if isinstance(result.get("initial"), dict) else result
    bets = page.get("bets")
    if not isinstance(bets, list):
        bets = _dedupe(_harvest_bets(page))
    shared = _by_event(page.get("events") or result.get("events"))
    out = []
    for bet in bets:
        if not isinstance(bet, dict) or not _bet_id(bet):
            continue
        events = {**shared, **_by_event(bet.get("events"))}
        legs = [
            {**leg, "eventInfo": events.get(str(leg.get("eventId")))}
            if isinstance(leg, dict) and str(leg.get("eventId")) in events else leg
            for leg in bet.get("selections") or []
        ]
        out.append({**bet, "selections": legs} if legs else bet)
    return out


def _by_event(events: Any) -> dict[str, dict]:
    if isinstance(events, dict):
        return {str(k): v for k, v in events.items() if isinstance(v, dict)}
    if isinstance(events, list):
        return {str(_first(e, "eventId", "id")): e for e in events if isinstance(e, dict)}
    return {}


def _harvest_bets(payload: Any) -> list[dict]:
    """Find the bet objects anywhere in a captured response.

    The envelope is unknown and has no reason to be stable, so this walks for
    objects that *look* like a bet — an identifier alongside a stake, odds or
    a settlement status — rather than reaching down a guessed path. Over-
    matching is cheap (duplicates are dropped and raw payloads are kept);
    missing the array entirely is not.
    """
    found: list[dict] = []
    stack = [payload]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if _looks_like_bet(node):
                found.append(node)
                continue  # don't also harvest its legs as bets
            stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
        elif isinstance(node, list):
            stack.extend(n for n in node if isinstance(n, (dict, list)))
    return found


_ID_KEYS = ("betid", "wagerid", "ticketid", "betreceiptid")
_BET_KEYS = ("stake", "wageramount", "betamount", "risk", "payout",
             "potentialreturn", "settlementstatus", "betstatus", "legs",
             "selections")


def _looks_like_bet(node: dict) -> bool:
    flat = {k.lower().replace("_", ""): v for k, v in node.items()}
    has_id = any(k in flat for k in _ID_KEYS) or (
        "id" in flat and any(k in flat for k in _BET_KEYS)
    )
    return has_id and any(k in flat for k in _BET_KEYS)


def _dedupe(bets: list[dict]) -> list[dict]:
    """One row per bet id. The same payload is often fetched twice as the
    page re-renders, and scrolling re-requests overlapping windows."""
    out, seen = [], set()
    for bet in bets:
        key = str(_first(bet, "betId", "id", "wagerId", "ticketId") or id(bet))
        if key in seen:
            continue
        seen.add(key)
        out.append(bet)
    return out


def _first(node: dict, *names):
    """First present, non-empty value among several candidate key names,
    matched case- and underscore-insensitively."""
    flat = {k.lower().replace("_", ""): v for k, v in node.items()}
    for name in names:
        value = flat.get(name.lower().replace("_", ""))
        if value not in (None, "", []):
            return value
    return None


def _to_num(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace("\u2212", "-").replace("$", "").replace(",", "").replace("+", ""))
    except (TypeError, ValueError):
        return None


def _to_decimal(value) -> Optional[float]:
    """The ``odds`` column is decimal at every book. DraftKings writes
    American, and no American price sits between -100 and +100, so anything in
    that range is decimal already."""
    n = _to_num(str(value).replace("\u2212", "-") if value is not None else None)
    if n is None:
        return None
    if abs(n) < 100:
        return n
    return round(1 + (n / 100 if n > 0 else 100 / -n), 4)


def _bet_type(raw: dict, leg_count: int) -> str:
    declared = str(_first(raw, "betType", "type", "wagerType") or "").lower()
    if "parlay" in declared or "accumulator" in declared:
        return "parlay"
    if "teaser" in declared:
        return "teaser"
    if "round" in declared:
        return "round_robin"
    if "straight" in declared or "single" in declared:
        return "straight"
    return "parlay" if leg_count > 1 else "straight"


def _profit(status: str, stake: float, payout: Optional[float]) -> float:
    """Profit, not return. A loss is the stake back out.

    DraftKings reports a payout that includes the stake, so the profit on a
    win is payout minus stake — subtracting it is the whole point, and
    forgetting to would overstate every winning bet by its own stake.
    """
    if status == "SETTLED_LOSS":
        return -float(stake)
    if status in ("SETTLED_WIN", "CASHED_OUT") and payout is not None:
        return float(payout) - float(stake)
    return 0.0
