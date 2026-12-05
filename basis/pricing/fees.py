"""Venue taker fees (SPEC §7.3). Pure.

Kalshi:      ceil_cent(0.07 * M * sum(c * p * (1 - p)))   -- one ceiling over the whole fill
Polymarket:  sum(round_5dp(c * r * p * (1 - p)))          -- exponent == 1 only, rounded per level
"""
from __future__ import annotations

from decimal import Decimal

from basis.models import FeeParams, PriceLevel
from basis.pricing.money import ceil_cent, round_5dp

KALSHI_FEE_BASE = Decimal("0.07")
ONE = Decimal("1")
ZERO = Decimal("0")


class FeeModelUnsupported(ValueError):
    """Fee model cannot be priced (router row 9, `FEE_MODEL_UNSUPPORTED`). Fail closed."""

    code = "FEE_MODEL_UNSUPPORTED"


def _variance_sum(levels: list[PriceLevel]) -> Decimal:
    return sum((lv.size * lv.price * (ONE - lv.price) for lv in levels), ZERO)


def kalshi_fee_at_rate(levels: list[PriceLevel], rate: Decimal) -> Decimal:
    """`rate` is the already-multiplied coefficient (0.07 * fee_multiplier)."""
    return ceil_cent(rate * _variance_sum(levels))


def kalshi_fee(levels: list[PriceLevel], multiplier: Decimal = ONE) -> Decimal:
    return kalshi_fee_at_rate(levels, KALSHI_FEE_BASE * multiplier)


def poly_fee(levels: list[PriceLevel], rate: Decimal) -> Decimal:
    return sum((round_5dp(lv.size * rate * lv.price * (ONE - lv.price)) for lv in levels), ZERO)


def leg_fee(fee: FeeParams, levels: list[PriceLevel]) -> Decimal:
    """Fee for one leg's fill levels under that venue's verified fee parameters."""
    if fee.model == "zero":
        return ZERO
    if fee.model == "kalshi_quadratic":
        return kalshi_fee_at_rate(levels, fee.rate)
    if fee.model == "poly_quadratic":
        if fee.exponent != 1:
            raise FeeModelUnsupported(f"polymarket fee exponent {fee.exponent} != 1")
        return poly_fee(levels, fee.rate)
    raise FeeModelUnsupported(f"fee model {fee.model!r}")
