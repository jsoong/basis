"""Executable depth walk + 1.5x stress size (SPEC §7.2, §7.5). Pure."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

from basis.models import PriceLevel

ZERO = Decimal("0")
ONE = Decimal("1")
DEPTH_BUFFER = Decimal("0.5")


@dataclass(frozen=True)
class DepthFill:
    contracts: Decimal
    cost: Decimal
    vwap: Decimal
    levels_used: list[PriceLevel]
    depth_available: Decimal


def depth_available(asks: list[PriceLevel]) -> Decimal:
    return sum((lv.size for lv in asks if lv.size > 0), ZERO)


def best_ask(asks: list[PriceLevel]) -> Decimal | None:
    prices = [lv.price for lv in asks if lv.size > 0]
    return min(prices) if prices else None


def walk(asks: list[PriceLevel], q: Decimal) -> DepthFill | None:
    """Greedily take `q` whole contracts from ascending asks. None if depth < q (or q <= 0)."""
    if q <= 0:
        return None
    remaining = q
    cost = ZERO
    used: list[PriceLevel] = []
    for lv in sorted((x for x in asks if x.size > 0), key=lambda x: x.price):
        take = min(lv.size, remaining)
        used.append(PriceLevel(price=lv.price, size=take))
        cost += take * lv.price
        remaining -= take
        if remaining <= 0:
            break
    if remaining > 0:
        return None
    return DepthFill(contracts=q, cost=cost, vwap=cost / q, levels_used=used, depth_available=depth_available(asks))


def stress_contracts(q: Decimal, buffer: Decimal = DEPTH_BUFFER) -> Decimal:
    """Qs = ceil((1 + buffer) * Q) -> ceil(1.5 * Q) at the default buffer."""
    return ((ONE + buffer) * q).to_integral_value(rounding=ROUND_CEILING)
