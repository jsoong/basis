"""Kalshi read-only adapter (Leg A). Unauthenticated GETs only (SPEC §4)."""
from __future__ import annotations

from decimal import Decimal

from basis.adapters.base import (
    DataMissing,
    HttpClient,
    HttpError,
    dec,
    parse_dt,
    sort_asks,
    sort_bids,
)
from basis.config import KALSHI_BASE_URL, KALSHI_FEE_BASE
from basis.models import FeeParams, LegQuote, PriceLevel, SeedPair, Side, Venue, VenueMarket
from basis.rules.canonical import build_rules_text, rules_sha256

# `no_sub_title` is deprecated and deliberately skipped.
RULES_FIELDS = ("title", "subtitle", "yes_sub_title", "rules_primary", "rules_secondary", "early_close_condition")
QUADRATIC_FEE_TYPES = ("quadratic", "quadratic_with_maker_fees")
ONE = Decimal("1")


def kalshi_fee(series: dict) -> FeeParams:
    fee_type = series.get("fee_type")
    mult = series.get("fee_multiplier")
    if fee_type in QUADRATIC_FEE_TYPES and mult is not None:
        try:
            rate = KALSHI_FEE_BASE * dec(mult)
        except DataMissing:
            rate = None
        if rate is not None:
            return FeeParams(model="kalshi_quadratic", rate=rate, source="series", verified=True)
    return FeeParams(model="none", rate=Decimal("0"), source="series", verified=False)


def _levels(rows) -> list[PriceLevel]:
    out = []
    for row in rows or []:  # guards JSON null
        if not row or len(row) < 2:
            continue
        out.append(PriceLevel(price=dec(row[0]), size=dec(row[1])))
    return out


def _invert(levels: list[PriceLevel]) -> list[PriceLevel]:
    """A resting bid at p on one side is an executable ask at 1 - p on the other."""
    return [PriceLevel(price=ONE - lv.price, size=lv.size) for lv in levels]


class KalshiAdapter:
    venue = Venue.KALSHI

    def __init__(self, client: HttpClient, base_url: str = KALSHI_BASE_URL):
        self.client = client
        self.base = base_url.rstrip("/")
        self._events: dict[str, dict] = {}
        self._series: dict[str, dict] = {}

    # --- metadata ---
    def _get(self, path: str, params: dict | None = None):
        return self.client.get(f"{self.base}{path}", params)

    def _event(self, event_ticker: str) -> dict:
        if event_ticker not in self._events:
            try:
                body = self._get(f"/events/{event_ticker}").data or {}
            except HttpError as exc:
                raise DataMissing(f"kalshi event {event_ticker}: {exc}") from exc
            self._events[event_ticker] = body.get("event") or {}
        return self._events[event_ticker]

    def _series_obj(self, series_ticker: str) -> dict:
        if series_ticker not in self._series:
            try:
                body = self._get(f"/series/{series_ticker}").data or {}
            except HttpError as exc:
                raise DataMissing(f"kalshi series {series_ticker}: {exc}") from exc
            self._series[series_ticker] = body.get("series") or {}
        return self._series[series_ticker]

    def get_market(self, seed: SeedPair) -> VenueMarket:
        return self.get_market_by_ticker(seed.kalshi_ticker)

    def get_market_by_ticker(self, ticker: str) -> VenueMarket:
        # Always validate existence first: /orderbook returns 200 + empty arrays for invalid tickers.
        try:
            body = self._get(f"/markets/{ticker}").data or {}
        except HttpError as exc:
            raise DataMissing(f"kalshi market {ticker}: {exc}") from exc
        m = body.get("market") or {}
        if not m.get("ticker"):
            raise DataMissing(f"kalshi market {ticker}: not found")

        event_ticker = m.get("event_ticker") or None
        series_ticker = None
        series: dict = {}
        if event_ticker:
            series_ticker = self._event(event_ticker).get("series_ticker") or None
        if series_ticker:
            series = self._series_obj(series_ticker)

        parts = {k: str(m[k]).strip() for k in RULES_FIELDS if isinstance(m.get(k), str) and m[k].strip()}
        sources = [s for s in (series.get("settlement_sources") or []) if isinstance(s, dict)]
        text = build_rules_text(Venue.KALSHI, parts, sources)
        close_time = parse_dt(m.get("close_time"))
        # `expiration_time` was removed from the API; never read it.
        expected = (
            parse_dt(m.get("expected_expiration_time"))
            or parse_dt(m.get("latest_expiration_time"))
            or close_time
        )
        return VenueMarket(
            venue=Venue.KALSHI,
            market_id=m["ticker"],
            event_id=event_ticker,
            series_id=series_ticker,
            title=str(m.get("title") or ""),
            url=f"https://kalshi.com/markets/{series_ticker.lower()}" if series_ticker else None,
            status=str(m.get("status") or "").lower(),
            close_time=close_time,
            expected_resolution_time=expected,
            rules_parts=parts,
            rules_text=text,
            rules_sha256=rules_sha256(text),
            settlement_sources=sources,
            contract_terms_url=series.get("contract_terms_url") or None,  # stored, never fetched
            fee=kalshi_fee(series),
            raw={"market": m, "series_ticker": series_ticker},
        )

    # --- books ---
    def get_quotes(self, market: VenueMarket) -> dict[Side, LegQuote]:
        try:
            res = self._get(f"/markets/{market.market_id}/orderbook")
        except HttpError as exc:
            raise DataMissing(f"kalshi orderbook {market.market_id}: {exc}") from exc
        fp = (res.data or {}).get("orderbook_fp") or {}
        yes_bids = _levels(fp.get("yes_dollars") or [])
        no_bids = _levels(fp.get("no_dollars") or [])
        common = dict(
            venue=Venue.KALSHI,
            market_id=market.market_id,
            fetched_at=res.fetched_at,
            venue_ts=None,
            mode=self.client.mode,
            synthetic=self.client.synthetic,
        )
        return {
            Side.YES: LegQuote(side=Side.YES, asks=sort_asks(_invert(no_bids)), bids=sort_bids(yes_bids), **common),
            Side.NO: LegQuote(side=Side.NO, asks=sort_asks(_invert(yes_bids)), bids=sort_bids(no_bids), **common),
        }

    # --- discovery ---
    def search(self, words: list[str], limit: int = 10, max_pages: int = 5) -> list[dict]:
        needles = [w.lower() for w in words]
        out: list[dict] = []
        cursor = None
        for _ in range(max_pages):
            params = {"status": "open", "mve_filter": "exclude", "limit": 1000}
            if cursor:
                params["cursor"] = cursor
            body = self._get("/markets", params).data or {}
            for m in body.get("markets") or []:
                hay = " ".join(str(m.get(k) or "") for k in ("ticker", "title", "subtitle", "yes_sub_title")).lower()
                if all(n in hay for n in needles):
                    out.append(
                        {
                            "venue": "kalshi",
                            "id": m.get("ticker"),
                            "event": m.get("event_ticker"),
                            "title": m.get("title"),
                            "detail": m.get("yes_sub_title") or m.get("subtitle") or "",
                            "close": m.get("close_time"),
                        }
                    )
                    if len(out) >= limit:
                        return out
            cursor = body.get("cursor")
            if not cursor:
                break
        return out
