"""Rounding helpers (SPEC §3). Pure."""
from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_EVEN, Decimal

CENT = Decimal("0.01")
FIVE_DP = Decimal("0.00001")
SIX_DP = Decimal("0.000001")


def ceil_cent(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_CEILING)


def round_5dp(x: Decimal) -> Decimal:
    return x.quantize(FIVE_DP, rounding=ROUND_HALF_EVEN)


def round_6dp(x: Decimal) -> Decimal:
    return x.quantize(SIX_DP, rounding=ROUND_HALF_EVEN)
