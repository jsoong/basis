"""Deterministic pricer (SPEC §7). Pure: zero I/O, zero LLM calls.

Leg A = Kalshi, Leg B = Polymarket. Two candidate structures, each buying one YES and one NO:
  S1 = Kalshi YES + Polymarket NO
  S2 = Polymarket YES + Kalshi NO
`price_pair` picks the structure the payoff label allows, searches the whole-contract size `Q` that
maximises net profit under the per-trade / per-event / independent per-venue bounds, and returns a
fully populated `PricingResult` (or `None` when the label or a fee model forbids pricing at all).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from basis.models import FeeParams, LegFill, LegQuote, PayoffLabel, PriceLevel, PricingResult, Side, Venue
from basis.pricing.carry import carry_drag
from basis.pricing.depth import DEPTH_BUFFER, DepthFill, best_ask, depth_available, stress_contracts, walk
from basis.pricing.fees import leg_fee

ZERO = Decimal("0")
ONE = Decimal("1")
MIN_NET_EDGE = Decimal("0.005")

SUBSET_LABELS = (PayoffLabel.SUBSET_A_IN_B, PayoffLabel.SUBSET_B_IN_A)
PRICEABLE_LABELS = (PayoffLabel.EQUIVALENT_NORMAL, PayoffLabel.AMBIGUOUS, *SUBSET_LABELS)


@dataclass(frozen=True)
class _Leg:
    venue: Venue
    side: Side
    market_id: str
    asks: list[PriceLevel]
    fee: FeeParams
    room: Decimal

    @property
    def best(self) -> Decimal | None:
        return best_ask(self.asks)


@dataclass(frozen=True)
class _Structure:
    yes: _Leg
    no: _Leg

    @property
    def gap(self) -> Decimal | None:
        """Top-of-book gap: 1 - (best YES ask + best NO ask). None if either book is empty."""
        if self.yes.best is None or self.no.best is None:
            return None
        return ONE - (self.yes.best + self.no.best)


def fee_supported(fee: FeeParams) -> bool:
    if fee.model == "none":
        return False
    return not (fee.model == "poly_quadratic" and fee.exponent != 1)


def _leg(venue: Venue, side: Side, quotes: dict[Side, LegQuote], fee: FeeParams, room: Decimal) -> _Leg:
    q = quotes.get(side)
    return _Leg(
        venue=venue,
        side=side,
        market_id=q.market_id if q else "",
        asks=sorted((lv for lv in q.asks if lv.size > 0), key=lambda lv: lv.price) if q else [],
        fee=fee,
        room=room,
    )


def _floor(x: Decimal) -> Decimal:
    return x.to_integral_value(rounding=ROUND_FLOOR)


def _floor_div(budget: Decimal, price: Decimal) -> Decimal | None:
    """floor(budget / price); None means unbounded (a free leg)."""
    return _floor(budget / price) if price > 0 else None


def _leg_fill(leg: _Leg, f: DepthFill) -> LegFill:
    return LegFill(
        venue=leg.venue,
        market_id=leg.market_id,
        side=leg.side,
        contracts=f.contracts,
        vwap=f.vwap,
        cost=f.cost,
        fee=leg_fee(leg.fee, f.levels_used),
        levels_used=f.levels_used,
        depth_available=f.depth_available,
    )


def choose_structure(
    label: PayoffLabel, s1: _Structure, s2: _Structure
) -> tuple[_Structure, str, Decimal | None]:
    """Returns (structure, name, trap_gap). Subset labels may ONLY trade their safe structure."""
    if label == PayoffLabel.SUBSET_A_IN_B:      # A=1 => B=1: safe = Poly YES + Kalshi NO
        return s2, "subset_safe", s1.gap
    if label == PayoffLabel.SUBSET_B_IN_A:      # B=1 => A=1: safe = Kalshi YES + Poly NO
        return s1, "subset_safe", s2.gap
    g1, g2 = s1.gap, s2.gap
    if g1 is None and g2 is not None:
        return s2, "equivalent_cheaper", None
    if g1 is not None and g2 is not None and g2 > g1:
        return s2, "equivalent_cheaper", None
    return s1, "equivalent_cheaper", None


def price_pair(
    *,
    pair_id: str,
    label: PayoffLabel,
    quotes_a: dict[Side, LegQuote],
    quotes_b: dict[Side, LegQuote],
    fee_a: FeeParams,
    fee_b: FeeParams,
    per_trade_cap: Decimal,
    event_room: Decimal,
    kalshi_room: Decimal,
    poly_room: Decimal,
    min_order_size: Decimal,
    days_to_resolution: float,
    skew_seconds: float,
    rf_rate: Decimal,
    kalshi_apy: Decimal,
    poly_apy: Decimal,
    min_net_edge: Decimal = MIN_NET_EDGE,
    depth_buffer: Decimal = DEPTH_BUFFER,
    fixed_q: Decimal | None = None,
) -> PricingResult | None:
    """Price one pair. `None` = pricing skipped (non-priceable label or unsupported fee model).

    `fixed_q` evaluates exactly that size (no search) and still records every failed check.
    """
    if label not in PRICEABLE_LABELS or not fee_supported(fee_a) or not fee_supported(fee_b):
        return None

    s1 = _Structure(
        yes=_leg(Venue.KALSHI, Side.YES, quotes_a, fee_a, kalshi_room),
        no=_leg(Venue.POLYMARKET, Side.NO, quotes_b, fee_b, poly_room),
    )
    s2 = _Structure(
        yes=_leg(Venue.POLYMARKET, Side.YES, quotes_b, fee_b, poly_room),
        no=_leg(Venue.KALSHI, Side.NO, quotes_a, fee_a, kalshi_room),
    )
    st, name, trap_gap = choose_structure(label, s1, s2)
    total_budget = min(per_trade_cap, event_room)
    q_min = max(ONE, min_order_size.to_integral_value(rounding=ROUND_CEILING))
    best_yes, best_no = st.yes.best, st.no.best
    top_gap = st.gap
    days = max(1.0, float(days_to_resolution))

    def evaluate(q: Decimal) -> tuple[PricingResult, bool]:
        qs = stress_contracts(q, depth_buffer)
        fy, fn = walk(st.yes.asks, q), walk(st.no.asks, q)
        sy, sn = walk(st.yes.asks, qs), walk(st.no.asks, qs)
        failures: list[str] = []
        yes_fill = _leg_fill(st.yes, fy) if fy else None
        no_fill = _leg_fill(st.no, fn) if fn else None
        fills_q = fy is not None and fn is not None
        fills_qs = sy is not None and sn is not None

        gross_pc = fees = carry = net = net_pc = capital = ZERO
        stressed: Decimal | None = None
        slippage = False
        if fills_q:
            cost = fy.cost + fn.cost
            fees = yes_fill.fee + no_fill.fee
            p_k = fy.vwap if st.yes.venue == Venue.KALSHI else fn.vwap
            p_p = fn.vwap if st.yes.venue == Venue.KALSHI else fy.vwap
            carry = carry_drag(q, p_k, p_p, rf_rate, kalshi_apy, poly_apy, days)
            gross_pc = (q - cost) / q
            net = q - cost - fees - carry
            net_pc = net / q
            capital = cost + fees
            if fills_qs:
                stressed = ONE - (sy.vwap + sn.vwap) - (fees + carry) / q
                # Exact cross-multiplied VWAP comparisons (no division noise).
                slips_at_q = best_yes is not None and best_no is not None and cost > (best_yes + best_no) * q
                slips_at_qs = (sy.cost + sn.cost) * q > cost * qs
                slippage = (
                    top_gap is not None and top_gap > 0
                    and (slips_at_q or slips_at_qs)
                    and (net <= 0 or stressed <= 0)
                )
        depth_ok = fills_q and fills_qs and stressed is not None and stressed > 0
        depth_flag = (not fills_q) or (not fills_qs) or slippage

        if not fills_q:
            failures.append("FILL_SHORTFALL")
        elif not fills_qs:
            failures.append("STRESS_FILL_SHORTFALL")
        elif stressed is not None and stressed <= 0:
            failures.append("STRESSED_EDGE_NOT_POSITIVE")
        if depth_flag:
            failures.append("DEPTH_INSUFFICIENT")
        if fills_q:
            if net <= 0:
                failures.append("EDGE_NOT_POSITIVE")
            elif net_pc < min_net_edge:
                failures.append("EDGE_BELOW_MIN")
            if capital > total_budget:
                failures.append("TRADE_BUDGET_EXCEEDED")
            if yes_fill.cost + yes_fill.fee > st.yes.room:
                failures.append(f"VENUE_ROOM_EXCEEDED_{st.yes.venue.value.upper()}")
            if no_fill.cost + no_fill.fee > st.no.room:
                failures.append(f"VENUE_ROOM_EXCEEDED_{st.no.venue.value.upper()}")

        result = PricingResult(
            pair_id=pair_id,
            structure=name,
            contracts=q,
            yes_fill=yes_fill,
            no_fill=no_fill,
            top_of_book_gap=top_gap if top_gap is not None else ZERO,
            gross_edge_per_contract=gross_pc,
            fees_total=fees,
            carry_total=carry,
            net_profit_total=net,
            net_edge_per_contract=net_pc,
            capital_required=capital,
            skew_seconds=float(skew_seconds),
            days_to_resolution=days,
            depth_ok=depth_ok,
            depth_failure_is_slippage_or_shortfall=depth_flag,
            stress_contracts=qs,
            stressed_edge=stressed,
            trap_gap=trap_gap,
            fee_sources=[f"{st.yes.venue.value}:{st.yes.fee.source}", f"{st.no.venue.value}:{st.no.fee.source}"],
            failures=failures,
        )
        return result, not failures

    if fixed_q is not None:
        return evaluate(fixed_q)[0]

    # Empty book on a required leg: nothing to size against -> shortfall at Q_min.
    if best_yes is None or best_no is None:
        result, _ = evaluate(q_min)
        result.failures.insert(0, "BOOK_EMPTY")
        return result

    bounds = [
        b for b in (
            _floor_div(total_budget, best_yes + best_no),
            _floor_div(st.yes.room, best_yes),
            _floor_div(st.no.room, best_no),
        ) if b is not None
    ]
    # All-free legs cannot be bounded by budget; bound by displayed depth instead.
    q_max = min(bounds) if bounds else min(depth_available(st.yes.asks), depth_available(st.no.asks))
    if q_max < q_min:
        result, _ = evaluate(q_min)
        result.failures.insert(0, "CAP_EXHAUSTED")
        return result

    best: PricingResult | None = None
    q = q_max
    while q >= q_min:
        result, feasible = evaluate(q)
        # Descending Q with >= keeps the SMALLER size on a net-profit tie.
        if feasible and (best is None or result.net_profit_total >= best.net_profit_total):
            best = result
        q -= ONE
    return best if best is not None else evaluate(q_min)[0]
