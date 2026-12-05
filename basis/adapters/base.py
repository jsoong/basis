"""Adapter Protocols, shared read-only HTTP client and pair-quote fetch (SPEC §4).

Every venue call is a keyless read-only GET. No trading SDKs, no authenticated endpoints.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Protocol, runtime_checkable
from urllib.parse import urlencode

import httpx

from basis.config import HTTP_RETRY_BACKOFF_S, HTTP_TIMEOUT_S, SKEW_MAX_S
from basis.models import LegQuote, Mode, PriceLevel, SeedPair, Side, Venue, VenueMarket


class AdapterError(Exception):
    """Base adapter failure. `code` is the router reason the pipeline should emit."""

    code = "DATA_MISSING"


class DataMissing(AdapterError):
    """Missing market, book, token ID, or unknown Polymarket `version` (router row 2)."""


class HttpError(Exception):
    def __init__(self, status: int, url: str, detail: str = ""):
        super().__init__(f"HTTP {status} for {url} {detail}".strip())
        self.status = status
        self.url = url


@dataclass(frozen=True)
class HttpResult:
    data: Any
    fetched_at: datetime


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def request_key(url: str, params: dict | None = None) -> str:
    """Stable identity of a GET request (used by snapshot record/replay)."""
    if not params:
        return f"GET {url}"
    return f"GET {url}?{urlencode(sorted((str(k), str(v)) for k, v in params.items()))}"


@runtime_checkable
class HttpClient(Protocol):
    mode: Mode
    synthetic: bool

    def get(self, url: str, params: dict | None = None) -> HttpResult: ...


class HttpxClient:
    """Live sync client: 10 s timeout, 2 retries on 429/5xx/transport errors (0.5 s, 1.5 s)."""

    mode = Mode.LIVE
    synthetic = False

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        timeout: float = HTTP_TIMEOUT_S,
        backoff: tuple[float, ...] = HTTP_RETRY_BACKOFF_S,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._client = client or httpx.Client(
            timeout=timeout, headers={"User-Agent": "basis-paper/0.1", "Accept": "application/json"}
        )
        self._backoff = tuple(backoff)
        self._sleep = sleep

    def get(self, url: str, params: dict | None = None) -> HttpResult:
        last: Exception | None = None
        for attempt in range(len(self._backoff) + 1):
            if attempt:
                self._sleep(self._backoff[attempt - 1])
            try:
                resp = self._client.get(url, params=params)
            except httpx.TransportError as exc:
                last = HttpError(0, url, type(exc).__name__)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                last = HttpError(resp.status_code, url)
                continue
            if resp.status_code >= 400:
                raise HttpError(resp.status_code, url)
            try:
                return HttpResult(data=resp.json(), fetched_at=utcnow())
            except ValueError as exc:
                raise HttpError(resp.status_code, url, "non-JSON body") from exc
        assert last is not None
        raise last

    def close(self) -> None:
        self._client.close()


@runtime_checkable
class VenueAdapter(Protocol):
    venue: Venue
    client: HttpClient

    def get_market(self, seed: SeedPair) -> VenueMarket: ...

    def get_quotes(self, market: VenueMarket) -> dict[Side, LegQuote]: ...

    def search(self, words: list[str], limit: int = 10) -> list[dict]: ...


# --- Parsing helpers ---------------------------------------------------------
def dec(x: Any) -> Decimal:
    """Decimal via str (never via float arithmetic). Raises DataMissing on junk."""
    try:
        return Decimal(str(x))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise DataMissing(f"not a number: {x!r}") from exc


def parse_dt(x: Any) -> datetime | None:
    """ISO 8601 (with `Z`) or epoch seconds/milliseconds -> aware UTC datetime; None if unparseable."""
    if x is None or x == "" or isinstance(x, bool):
        return None
    if isinstance(x, datetime):
        return x.astimezone(timezone.utc) if x.tzinfo else x.replace(tzinfo=timezone.utc)
    s = str(x).strip()
    try:
        n = float(s)
    except ValueError:
        n = None
    if n is not None:
        if n > 1e11:  # epoch milliseconds
            n /= 1000.0
        try:
            return datetime.fromtimestamp(n, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone(timezone.utc) if d.tzinfo else d.replace(tzinfo=timezone.utc)


def sort_asks(levels: list[PriceLevel]) -> list[PriceLevel]:
    return sorted((lv for lv in levels if lv.size > 0), key=lambda lv: lv.price)


def sort_bids(levels: list[PriceLevel]) -> list[PriceLevel]:
    return sorted((lv for lv in levels if lv.size > 0), key=lambda lv: lv.price, reverse=True)


# --- Pair fetch ---------------------------------------------------------------
@dataclass
class PairQuotes:
    quotes_a: dict[Side, LegQuote]
    quotes_b: dict[Side, LegQuote]
    skew_seconds: float
    refetched: bool = False


@dataclass
class PairData:
    seed: SeedPair
    market_a: VenueMarket
    market_b: VenueMarket
    quotes: PairQuotes


def latest_ts(quotes: dict[Side, LegQuote]) -> datetime:
    """Latest observation time of a venue's books.

    Uses `fetched_at` on both venues. Polymarket's book `timestamp` is the time of the book's last
    *change* (hours old on a quiet book) and Kalshi publishes none, so mixing them would measure
    book quietness, not cross-venue skew. `venue_ts` stays on the LegQuote for the receipt.
    """
    return max(q.fetched_at for q in quotes.values())


def compute_skew(quotes_a: dict[Side, LegQuote], quotes_b: dict[Side, LegQuote]) -> float:
    return abs((latest_ts(quotes_a) - latest_ts(quotes_b)).total_seconds())


def get_pair_quotes(
    a: VenueAdapter,
    b: VenueAdapter,
    ma: VenueMarket,
    mb: VenueMarket,
    *,
    skew_max_s: float = SKEW_MAX_S,
) -> PairQuotes:
    """Fetch both venues concurrently. LIVE: if skew > max, refetch both books once, then pass through."""

    def once() -> PairQuotes:
        with ThreadPoolExecutor(max_workers=2) as ex:
            fa = ex.submit(a.get_quotes, ma)
            fb = ex.submit(b.get_quotes, mb)
            qa, qb = fa.result(), fb.result()
        return PairQuotes(qa, qb, compute_skew(qa, qb))

    pq = once()
    live = a.client.mode == Mode.LIVE and b.client.mode == Mode.LIVE
    if live and pq.skew_seconds > skew_max_s:
        pq = once()
        pq.refetched = True
    return pq


def fetch_pair(seed: SeedPair, a: VenueAdapter, b: VenueAdapter) -> PairData:
    """Markets (existence validated first) then both books. Raises DataMissing on any gap."""
    ma = a.get_market(seed)
    mb = b.get_market(seed)
    return PairData(seed=seed, market_a=ma, market_b=mb, quotes=get_pair_quotes(a, b, ma, mb))
