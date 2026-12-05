"""Human review actions (SPEC §11).

A reviewer can only do three things: resolve an `UNCLEAR` Tier 1 dimension, approve, or reject.
The payoff label is never typed in by hand: `effective_label` re-derives it with the same pure
function the verifier uses. Approval goes through `paper_broker.execute`, which re-runs every
BLOCK row, so a human cannot approve past the kill switch, a changed rulebook or a failed quote.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from basis.execution.paper_broker import TRADEABLE_LABELS, BrokerReject, execute
from basis.ledger.receipts import append_receipt
from basis.models import (
    Decision,
    PaperTrade,
    PayoffLabel,
    Precedent,
    Relation,
    ReviewItem,
    Route,
    RulesCheckResult,
    VenueMarket,
)
from basis.review.precedents import PrecedentMemory
from basis.routing.router import RouterConfig
from basis.rules.labels import DIMENSIONS, derive_label_from_pairs

RESOLVABLE = (Relation.SAME, Relation.A_NARROWER, Relation.B_NARROWER, Relation.DIFFERENT)


class ReviewError(Exception):
    """The review action was refused; nothing was written."""


# --- readers ----------------------------------------------------------------------------------
def pending(store) -> list[dict]:
    return store.find("review_queue", status="PENDING")


def load_item(store, review_id: str) -> ReviewItem:
    rows = store.find("review_queue", review_id=review_id)
    if not rows:
        raise ReviewError(f"unknown review item {review_id}")
    return ReviewItem.model_validate(rows[-1])


def load_decision(store, decision_id: str) -> Decision:
    """The decision exactly as it was receipted (the reviewer judges what was recorded)."""
    for r in store.find("receipts"):
        if r.get("kind") == "decision" and r.get("payload", {}).get("decision_id") == decision_id:
            return Decision.model_validate(r["payload"])
    raise ReviewError(f"no decision receipt for {decision_id}")


# --- pure label logic -------------------------------------------------------------------------
def unclear_dimensions(rules: RulesCheckResult) -> list[str]:
    """Tier 1 dimensions a reviewer must resolve: `UNCLEAR` findings and missing dimensions."""
    seen = {f.dimension for f in rules.findings}
    unclear = {f.dimension for f in rules.findings if f.relation == Relation.UNCLEAR}
    return [d for d in DIMENSIONS if d in unclear or d not in seen]


def effective_label(rules: RulesCheckResult, resolved: dict[str, Relation] | None = None) -> PayoffLabel:
    """Re-derive the label after the reviewer resolves UNCLEAR dimensions (pure).

    Only dimensions the verifier left UNCLEAR (or omitted) can be resolved; a resolution offered for
    any other dimension is ignored, so a reviewer cannot overwrite a quote-verified finding.
    """
    resolved = {d: Relation(r) for d, r in (resolved or {}).items()}
    open_dims = set(unclear_dimensions(rules))
    pairs: list[tuple[str, Relation]] = []
    for f in rules.findings:
        if f.relation == Relation.UNCLEAR and f.dimension in resolved and resolved[f.dimension] in RESOLVABLE:
            pairs.append((f.dimension, resolved[f.dimension]))
        else:
            pairs.append((f.dimension, f.relation))
    seen = {f.dimension for f in rules.findings}
    for d in open_dims - seen:
        if d in resolved and resolved[d] in RESOLVABLE:
            pairs.append((d, resolved[d]))
    return derive_label_from_pairs(pairs, rules.settlement_source_hard_conflict)


def approval_blockers(decision: Decision, label: PayoffLabel) -> list[str]:
    """Why Approve is disabled (empty list = enabled). The broker re-checks all of this and more."""
    out: list[str] = []
    if decision.route != Route.ESCALATE:
        out.append(f"route is {decision.route.value}, not ESCALATE")
    if label not in TRADEABLE_LABELS:
        out.append(f"label {label.value} is not tradeable")
    p = decision.pricing
    if p is None or p.yes_fill is None or p.no_fill is None:
        out.append("the pair was not priced")
        return out
    if p.failures:
        out.append("pricing recorded failed checks: " + ", ".join(p.failures))
    if label in TRADEABLE_LABELS:
        expected = "subset_safe" if label != PayoffLabel.EQUIVALENT_NORMAL else "equivalent_cheaper"
        if p.structure != expected:
            out.append(f"priced as {p.structure}; {label.value} needs {expected} (re-run the cycle to re-price)")
    return out


def default_key_difference(decision: Decision) -> str:
    for f in decision.rules.findings:
        if f.relation != Relation.SAME and f.explanation.strip():
            return f"{f.dimension}: {f.explanation.strip()}"
    return ", ".join(decision.reasons)


# --- submit -----------------------------------------------------------------------------------
@dataclass
class ReviewOutcome:
    item: ReviewItem
    label: PayoffLabel
    precedent: Precedent
    receipt: dict
    trade: PaperTrade | None = None
    memory_backend: str = "Local"


def submit(
    store,
    review_id: str,
    action: Literal["approve", "reject"],
    *,
    router_config: RouterConfig,
    kill_switch: bool,
    market_a: VenueMarket | None = None,
    market_b: VenueMarket | None = None,
    resolved_dimensions: dict[str, Relation] | None = None,
    note: str = "",
    key_difference: str = "",
    category: str = "",
    memory: PrecedentMemory | None = None,
    now: datetime | None = None,
) -> ReviewOutcome:
    """Record a reviewer verdict.

    Approve: fill on paper first (the broker re-runs every BLOCK row); if it refuses, a
    `broker_reject` receipt is appended, the item stays PENDING and `ReviewError` is raised.
    Then, for both actions: write the `Precedent`, append a `review_outcome` receipt and close
    the review item.
    """
    if action not in ("approve", "reject"):
        raise ReviewError(f"unknown action {action!r}")
    now = now or datetime.now(timezone.utc)
    item = load_item(store, review_id)
    if item.status != "PENDING":
        raise ReviewError(f"review {review_id} is already {item.status}")
    decision = load_decision(store, item.decision_id)
    resolved = {
        d: Relation(r) for d, r in (resolved_dimensions or {}).items() if d in unclear_dimensions(decision.rules)
    }
    label = effective_label(decision.rules, resolved)

    trade: PaperTrade | None = None
    if action == "approve":
        blockers = approval_blockers(decision, label)
        if blockers:
            raise ReviewError("cannot approve: " + "; ".join(blockers))
        try:
            trade = execute(
                decision, market_a, market_b, store, router_config, kill_switch=kill_switch,
                approved_by="human", effective_label=label,
                book_age_s=decision.caps_applied.get("book_age_s"), now=now,
            )
        except BrokerReject as exc:
            append_receipt(
                store, "broker_reject",
                {"decision_id": decision.decision_id, "pair_id": decision.pair_id, "review_id": review_id,
                 "codes": exc.codes, "approved_by": "human"},
                now=now,
            )
            raise ReviewError("broker refused the approval: " + ", ".join(exc.codes)) from exc

    quotes: list[str] = []
    for f in decision.rules.findings:
        for q in (f.quote_a, f.quote_b):
            if q.verified and q.text.strip() and q.text not in quotes:
                quotes.append(q.text)
    precedent = Precedent(
        precedent_id=f"P-{uuid.uuid4().hex[:12]}",
        pair_id=decision.pair_id,
        category=category,
        title_a=market_a.title if market_a is not None else "",
        title_b=market_b.title if market_b is not None else "",
        human_label=label,
        key_difference=(key_difference or note or default_key_difference(decision)).strip(),
        quotes=quotes,
        created_at=now,
    )
    memory = memory or PrecedentMemory(store)
    backend = memory.remember(precedent)

    status = "APPROVED" if action == "approve" else "REJECTED"
    receipt = append_receipt(
        store, "review_outcome",
        {
            "review_id": review_id, "decision_id": decision.decision_id, "pair_id": decision.pair_id,
            "status": status, "verifier_label": decision.rules.label.value, "reviewer_label": label.value,
            "resolved_dimensions": {d: r.value for d, r in resolved.items()}, "reviewer_note": note,
            "precedent_id": precedent.precedent_id, "trade_id": trade.trade_id if trade else None,
            "precedent_backend": backend, "synthetic": decision.synthetic,
        },
        now=now,
    )
    patch = {
        "status": status, "resolved_dimensions": {d: r.value for d, r in resolved.items()},
        "reviewer_label": label.value, "reviewer_note": note, "resolved_at": now.isoformat(),
    }
    store.update("review_queue", "review_id", review_id, patch)
    item = item.model_copy(update={
        "status": status, "resolved_dimensions": resolved, "reviewer_label": label,
        "reviewer_note": note, "resolved_at": now,
    })
    return ReviewOutcome(item=item, label=label, precedent=precedent, receipt=receipt, trade=trade, memory_backend=backend)
