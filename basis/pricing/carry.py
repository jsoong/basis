"""Venue-weighted carry drag (SPEC §7.4). Pure.

carry = Q * (p_K * (r_f - r_K) + p_P * (r_f - r_P)) * d / 365,  d = max(1, days to later resolution)
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

DAYS_PER_YEAR = Decimal("365")


def carry_drag(
    q: Decimal,
    p_kalshi: Decimal,
    p_poly: Decimal,
    rf_rate: Decimal,
    kalshi_apy: Decimal,
    poly_apy: Decimal,
    days: float | int | Decimal,
) -> Decimal:
    d = max(Decimal("1"), Decimal(str(days)))
    return q * (p_kalshi * (rf_rate - kalshi_apy) + p_poly * (rf_rate - poly_apy)) * d / DAYS_PER_YEAR


def days_to_resolution(now: datetime, *resolution_times: datetime | None) -> float:
    """Days until the LATER expected resolution, floored at 1. Unknown times count as 1 day."""
    known = [t for t in resolution_times if t is not None]
    if not known:
        return 1.0
    return max(1.0, (max(known) - now).total_seconds() / 86400.0)
