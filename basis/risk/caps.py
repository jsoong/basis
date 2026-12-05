"""Per-trade, per-event and independent per-venue room caps + kill-switch rule (SPEC §8). Pure: no I/O.

Open notional = sum(cost + fee) of OPEN paper trades. The caller reads the trades and the
kill-switch file; this module only does the arithmetic.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from basis.models import GateState, PaperTrade, Tier2Disclosure, Venue

ZERO = Decimal("0")
PILOT_MAX_NOTIONAL = Decimal("25")
EVENT_MAX_NOTIONAL = Decimal("50")
VENUE_MAX_NOTIONAL = Decimal("150")
TIER2_MULT = {"high": Decimal("0.5"), "medium": Decimal("0.75"), "low": Decimal("1.0")}
SCALED_MULT = Decimal("4")
_SEVERITY_ORDER = ("low", "medium", "high")


@dataclass(frozen=True)
class Caps:
    per_trade_cap: Decimal
    event_room: Decimal
    kalshi_room: Decimal
    poly_room: Decimal
    tier2_severity: str
    tier2_mult: Decimal
    stage_mult: Decimal
    open_event_notional: Decimal
    open_kalshi_notional: Decimal
    open_poly_notional: Decimal

    def as_dict(self) -> dict:
        return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in self.__dict__.items()}


def worst_tier2_severity(tier2: Iterable[Tier2Disclosure]) -> str:
    """Highest severity among the disclosures; no disclosures -> `low`."""
    worst = 0
    for d in tier2:
        worst = max(worst, _SEVERITY_ORDER.index(d.severity))
    return _SEVERITY_ORDER[worst]


def stage_multiplier(gate: GateState) -> Decimal:
    return SCALED_MULT if gate.stage == "SCALED" else Decimal("1")


def open_notional(
    trades: Iterable[PaperTrade], event_id: str | None
) -> tuple[Decimal, dict[Venue, Decimal]]:
    """(open notional on `event_id`, open notional per venue) over OPEN trades."""
    event_total = ZERO
    venue_total = {Venue.KALSHI: ZERO, Venue.POLYMARKET: ZERO}
    for t in trades:
        if t.status != "OPEN":
            continue
        for fill in (t.yes_fill, t.no_fill):
            venue_total[fill.venue] += fill.cost + fill.fee
        if event_id is not None and t.event_id == event_id:
            event_total += t.yes_fill.cost + t.yes_fill.fee + t.no_fill.cost + t.no_fill.fee
    return event_total, venue_total


def compute_caps(
    trades: Iterable[PaperTrade],
    event_id: str | None,
    tier2: Iterable[Tier2Disclosure],
    gate: GateState,
) -> Caps:
    severity = worst_tier2_severity(tier2)
    t2 = TIER2_MULT[severity]
    sm = stage_multiplier(gate)
    open_event, open_venue = open_notional(trades, event_id)
    return Caps(
        per_trade_cap=PILOT_MAX_NOTIONAL * sm,
        event_room=max(ZERO, EVENT_MAX_NOTIONAL * t2 * sm - open_event),
        kalshi_room=max(ZERO, VENUE_MAX_NOTIONAL * t2 * sm - open_venue[Venue.KALSHI]),
        poly_room=max(ZERO, VENUE_MAX_NOTIONAL * t2 * sm - open_venue[Venue.POLYMARKET]),
        tier2_severity=severity,
        tier2_mult=t2,
        stage_mult=sm,
        open_event_notional=open_event,
        open_kalshi_notional=open_venue[Venue.KALSHI],
        open_poly_notional=open_venue[Venue.POLYMARKET],
    )


def kill_switch_on(env_flag: bool, file_state: dict | None) -> bool:
    """`KILL_SWITCH=true`, or a kill-switch file that does not explicitly say `"active": false`.

    `file_state` is the parsed `data/state/kill_switch.json` (None = no file). An unreadable file is
    passed as `{}` by the caller and therefore counts as active (fail closed).
    """
    if env_flag:
        return True
    if file_state is None:
        return False
    return file_state.get("active", True) is not False
