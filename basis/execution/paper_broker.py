"""Paper broker (SPEC §10). Records simulated fills only: there is no order-placement code here.

`execute()` rejects `pricing is None`, missing fills and non-tradeable labels, and re-runs every
BLOCK row of the router (kill switch included) before it records a `PaperTrade` + receipt.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal

from basis.ledger.receipts import append_receipt
from basis.models import Decision, Mode, PaperTrade, PayoffLabel, Route, VenueMarket
from basis.routing import reasons as R
from basis.routing.router import RouterConfig, block_codes

TRADEABLE_LABELS = (PayoffLabel.EQUIVALENT_NORMAL, PayoffLabel.SUBSET_A_IN_B, PayoffLabel.SUBSET_B_IN_A)


class BrokerReject(Exception):
    """The trade was refused. `codes` carries the reason codes (first is primary)."""

    def __init__(self, codes: list[str], detail: str = ""):
        self.codes = list(codes)
        super().__init__(f"{', '.join(self.codes)}{': ' + detail if detail else ''}")


def execute(
    decision: Decision,
    market_a: VenueMarket | None,
    market_b: VenueMarket | None,
    store,
    config: RouterConfig,
    *,
    kill_switch: bool,
    approved_by: Literal["auto", "human"] = "auto",
    effective_label: PayoffLabel | None = None,
    book_age_s: float | None = None,
    now: datetime | None = None,
) -> PaperTrade:
    """Fill `decision` on paper. Raises `BrokerReject` instead of recording anything doubtful.

    `effective_label` is the label a human reviewer resolved an AMBIGUOUS pair to (M6); automatic
    fills always use the verifier's own label.
    """
    if kill_switch:
        raise BrokerReject([R.KILL_SWITCH])
    pricing = decision.pricing
    if pricing is None:
        raise BrokerReject(["PRICING_MISSING"], "decision has no pricing")
    if pricing.yes_fill is None or pricing.no_fill is None:
        raise BrokerReject(["FILL_MISSING"], "a leg has no fill")
    if approved_by == "auto":
        if decision.route != Route.AUTO:
            raise BrokerReject(["ROUTE_NOT_AUTO"], f"route is {decision.route.value}")
        label = decision.rules.label
        if label != PayoffLabel.EQUIVALENT_NORMAL:
            raise BrokerReject(["LABEL_NOT_TRADEABLE"], label.value)
    else:
        if decision.route != Route.ESCALATE:
            raise BrokerReject(["ROUTE_NOT_ESCALATE"], f"route is {decision.route.value}")
        label = effective_label or decision.rules.label
        if label not in TRADEABLE_LABELS:
            raise BrokerReject(["LABEL_NOT_TRADEABLE"], label.value)
        expected = "subset_safe" if label != PayoffLabel.EQUIVALENT_NORMAL else "equivalent_cheaper"
        if pricing.structure != expected:
            raise BrokerReject(["STRUCTURE_MISMATCH"], f"{pricing.structure} priced, {label.value} approved")
    if pricing.failures:
        raise BrokerReject(pricing.failures, "pricing recorded failed checks")

    blocks = block_codes(
        decision.rules, pricing, market_a, market_b, config,
        kill_switch=kill_switch, book_age_s=book_age_s, mode=decision.mode,
    )
    if blocks:
        raise BrokerReject(blocks)

    yes, no = pricing.yes_fill, pricing.no_fill
    trade = PaperTrade(
        trade_id=f"T-{uuid.uuid4().hex[:12]}",
        decision_id=decision.decision_id,
        pair_id=decision.pair_id,
        event_id=decision.event_id,
        approved_by=approved_by,
        yes_fill=yes,
        no_fill=no,
        contracts=pricing.contracts,
        cost_total=yes.cost + no.cost,
        fees_total=yes.fee + no.fee,
        payout_if_normal=pricing.contracts,  # $1 per contract pair in a normal state
        created_at=now or datetime.now(timezone.utc),
    )
    doc = trade.model_dump(mode="json")
    doc["synthetic"] = decision.synthetic
    doc["mode"] = decision.mode.value if isinstance(decision.mode, Mode) else decision.mode
    doc["paper"] = True
    store.insert("paper_trades", doc)
    append_receipt(store, "paper_trade", doc, now=trade.created_at)
    return trade
