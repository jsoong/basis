"""Polymarket read-only adapter (Leg B): Gamma metadata + CLOB books (SPEC §4). Keyless GETs only."""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any

from basis.adapters.base import (
    DataMissing,
    HttpClient,
    HttpError,
    dec,
    parse_dt,
    sort_asks,
    sort_bids,
)
from basis.config import POLY_CLOB_URL, POLY_GAMMA_URL
from basis.models import FeeParams, LegQuote, PriceLevel, SeedPair, Side, Venue, VenueMarket
from basis.rules.canonical import build_rules_text, rules_sha256

# Nov 20, 2026 category schedule. Unverified by construction -> ESCALATE: FEE_UNVERIFIED.
CATEGORY_FEE_RATES: dict[str, Decimal] = {
    **{c: Decimal("0.05") for c in ("sports", "finance", "tech", "elections", "combos", "crypto_short_updown", "other")},
    **{c: Decimal("0.01") for c in ("weather", "econ", "culture", "mentions", "crypto", "politics_non_election")},
    "geopolitics": Decimal("0.00"),
}
TOKEN_FIELD_BY_VERSION = {"v2": "positionIds", "v1": "clobTokenIds"}


def as_list(x: Any) -> list:
    """Accept a native list or a JSON-encoded string list; anything else -> []."""
    if isinstance(x, list):
        return x
    if isinstance(x, str):
        try:
            v = json.loads(x)
        except ValueError:
            return []
        return v if isinstance(v, list) else []
    return []


def _numeric(x: Any) -> Decimal | None:
    if x is None or isinstance(x, bool):
        return None
    try:
        return dec(x)
    except DataMissing:
        return None


def token_ids(market: dict, yes_outcome: str) -> tuple[str, str]:
    """Strict `version` dispatch + case-insensitive outcome match -> (yes_token_id, no_token_id)."""
    version = market.get("version")
    field = TOKEN_FIELD_BY_VERSION.get(version) if isinstance(version, str) else None
    if field is None:
        raise DataMissing(f"polymarket unknown version: {version!r}")
    tokens = [str(t) for t in as_list(market.get(field)) if str(t)]
    outcomes = [str(o) for o in as_list(market.get("outcomes"))]
    if len(outcomes) != 2 or len(tokens) != 2:
        raise DataMissing(f"polymarket needs 2 outcomes and 2 {field} (got {len(outcomes)}/{len(tokens)})")
    want = yes_outcome.strip().lower()
    matches = [i for i, o in enumerate(outcomes) if o.strip().lower() == want]
    if len(matches) != 1:
        raise DataMissing(f"polymarket outcome {yes_outcome!r} not in {outcomes}")
    i = matches[0]
    return tokens[i], tokens[1 - i]


def poly_fee(market: dict, seed: SeedPair) -> FeeParams:
    if market.get("feesEnabled") is False:
        return FeeParams(model="zero", rate=Decimal("0"), source="gamma_feeSchedule", verified=True)
    sched = market.get("feeSchedule")
    rate = _numeric(sched.get("rate")) if isinstance(sched, dict) else None
    if rate is not None:
        if sched.get("exponent", 1) != 1:  # fail closed
            return FeeParams(model="none", rate=Decimal("0"), exponent=0, source="gamma_feeSchedule", verified=False)
        return FeeParams(model="poly_quadratic", rate=rate, exponent=1, source="gamma_feeSchedule", verified=True)
    if seed.poly_fee_rate_override is not None:
        r = seed.poly_fee_rate_override
        return FeeParams(model="poly_quadratic" if r > 0 else "zero", rate=r, source="seed_override", verified=False)
    r = CATEGORY_FEE_RATES.get(seed.category.strip().lower(), CATEGORY_FEE_RATES["other"])
    return FeeParams(model="poly_quadratic" if r > 0 else "zero", rate=r, source="category_table", verified=False)


def _status(m: dict) -> str:
    if m.get("closed") is True or m.get("archived") is True:
        return "closed"
    return "active" if m.get("active") is True else "inactive"


def _levels(rows) -> list[PriceLevel]:
    out = []
    for row in rows or []:
        if isinstance(row, dict) and row.get("price") is not None and row.get("size") is not None:
            out.append(PriceLevel(price=dec(row["price"]), size=dec(row["size"])))
    return out


class PolymarketAdapter:
    venue = Venue.POLYMARKET

    def __init__(self, client: HttpClient, gamma_url: str = POLY_GAMMA_URL, clob_url: str = POLY_CLOB_URL):
        self.client = client
        self.gamma = gamma_url.rstrip("/")
        self.clob = clob_url.rstrip("/")

    # --- metadata ---
    def get_market(self, seed: SeedPair) -> VenueMarket:
        if seed.poly_market_id:
            url = f"{self.gamma}/markets/{seed.poly_market_id}"
        elif seed.poly_slug:
            url = f"{self.gamma}/markets/slug/{seed.poly_slug}"
        else:
            raise DataMissing(f"{seed.pair_id}: no poly_market_id or poly_slug")
        try:
            m = self.client.get(url).data
        except HttpError as exc:
            raise DataMissing(f"polymarket market {url}: {exc}") from exc
        if isinstance(m, list):
            m = m[0] if m else None
        if not isinstance(m, dict) or not (m.get("id") or m.get("conditionId")):
            raise DataMissing(f"polymarket market not found: {url}")
        return self.parse_market(m, seed)

    def parse_market(self, m: dict, seed: SeedPair) -> VenueMarket:
        yes_id, no_id = token_ids(m, seed.poly_yes_outcome)
        events = [e for e in as_list(m.get("events")) if isinstance(e, dict)]
        ev = events[0] if events else {}
        parts_raw = {
            "title": m.get("question"),
            "description": m.get("description") or ev.get("description"),
            "resolution_source": m.get("resolutionSource"),
            "end_date": m.get("endDate"),
        }
        parts = {k: str(v).strip() for k, v in parts_raw.items() if isinstance(v, str) and v.strip()}
        text = build_rules_text(Venue.POLYMARKET, parts)
        end = parse_dt(m.get("endDate"))
        expected = end
        if end is not None and seed.category.strip().lower() == "sports":
            expected = end + timedelta(days=1)  # sports endDate is game time; carry assumes +1 day
        slug = ev.get("slug") or m.get("slug")
        return VenueMarket(
            venue=Venue.POLYMARKET,
            market_id=str(m.get("id") or m.get("conditionId")),
            event_id=str(ev["id"]) if ev.get("id") is not None else None,
            title=str(m.get("question") or ""),
            url=f"https://polymarket.com/event/{slug}" if slug else None,
            status=_status(m),
            close_time=end,
            expected_resolution_time=expected,
            rules_parts=parts,
            rules_text=text,
            rules_sha256=rules_sha256(text),
            fee=poly_fee(m, seed),
            yes_token_id=yes_id,
            no_token_id=no_id,
            protocol_version=m.get("version"),
            min_order_size=_numeric(m.get("orderMinSize")) or Decimal("1"),
            tick_size=_numeric(m.get("orderPriceMinTickSize")),
            raw={"market": m},
        )

    # --- books ---
    def _book(self, market: VenueMarket, token_id: str | None, side: Side) -> LegQuote:
        if not token_id:
            raise DataMissing(f"polymarket {market.market_id}: missing {side.value} token id")
        try:
            res = self.client.get(f"{self.clob}/book", {"token_id": token_id})
        except HttpError as exc:
            raise DataMissing(f"polymarket book {token_id}: {exc}") from exc
        book = res.data if isinstance(res.data, dict) else {}
        # The book's own values supersede Gamma's (they are what the matching engine enforces).
        mos = _numeric(book.get("min_order_size"))
        if mos is not None:
            market.min_order_size = max(market.min_order_size, mos) if side == Side.NO else mos
        tick = _numeric(book.get("tick_size"))
        if tick is not None:
            market.tick_size = tick
        return LegQuote(
            venue=Venue.POLYMARKET,
            market_id=market.market_id,
            side=side,
            asks=sort_asks(_levels(book.get("asks"))),
            bids=sort_bids(_levels(book.get("bids"))),
            fetched_at=res.fetched_at,
            venue_ts=parse_dt(book.get("timestamp")),
            mode=self.client.mode,
            synthetic=self.client.synthetic,
        )

    def get_quotes(self, market: VenueMarket) -> dict[Side, LegQuote]:
        return {
            Side.YES: self._book(market, market.yes_token_id, Side.YES),
            Side.NO: self._book(market, market.no_token_id, Side.NO),
        }

    # --- discovery ---
    def search(self, words: list[str], limit: int = 10) -> list[dict]:
        needles = [w.lower() for w in words]
        seen: set[str] = set()
        out: list[dict] = []

        def add(m: dict) -> None:
            key = str(m.get("id") or m.get("conditionId") or "")
            if not key or key in seen or m.get("closed") is True:
                return
            seen.add(key)
            if m.get("conditionId"):
                seen.add(str(m["conditionId"]))
            out.append(
                {
                    "venue": "polymarket",
                    "id": m.get("id"),
                    "slug": m.get("slug"),
                    "title": m.get("question"),
                    "detail": f"version={m.get('version')} outcomes={m.get('outcomes')}",
                    "close": m.get("endDate"),
                }
            )

        def attempt(url: str, params: dict):
            try:
                return self.client.get(url, params).data
            except HttpError:
                return None

        found = attempt(
            f"{self.gamma}/public-search",
            {"q": " ".join(words), "events_status": "active", "limit_per_type": 20},
        )
        if isinstance(found, dict):
            for ev in found.get("events") or []:
                for m in (ev.get("markets") or []) if isinstance(ev, dict) else []:
                    if isinstance(m, dict):
                        add(m)
        # Both the default listing and ?version=v2, deduplicated by id / conditionId.
        for extra in ({}, {"version": "v2"}):
            listing = attempt(f"{self.gamma}/markets", {"closed": "false", "limit": 500, **extra})
            for m in listing if isinstance(listing, list) else []:
                if isinstance(m, dict) and all(
                    n in f"{m.get('question') or ''} {m.get('slug') or ''}".lower() for n in needles
                ):
                    add(m)
        return out[:limit]
