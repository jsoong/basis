"""Fail-closed decision table (SPEC §9 rows 1-23 + §16 LOW_DECISION_CONFIDENCE). Pure: no I/O.

Evaluated strictly top to bottom: every BLOCK row, then (only if none fired) every ESCALATE row,
then AUTO. The returned reasons are the fired codes of the winning tier in table order; the first
one is primary. Anything unexpected resolves to BLOCK or ESCALATE, never AUTO.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from basis.models import GateState, Mode, PayoffLabel, PricingResult, Route, RulesCheckResult, VenueMarket
from basis.routing import reasons as R

OPEN_STATUSES = ("open", "active")
SUBSET_LABELS = (PayoffLabel.SUBSET_A_IN_B, PayoffLabel.SUBSET_B_IN_A)
ZERO = Decimal("0")


@dataclass(frozen=True)
class RouterConfig:
    auto_series_allowlist: frozenset[str] = frozenset()
    tier2_high_escalates: bool = True
    min_net_edge: Decimal = Decimal("0.005")
    wide_gap: Decimal = Decimal("0.08")
    skew_max_s: float = 5.0
    book_max_age_s: float = 30.0
    decision_equiv_min: float = 0.90

    @classmethod
    def from_settings(cls, settings) -> "RouterConfig":
        return cls(
            auto_series_allowlist=frozenset(settings.auto_series_allowlist_set),
            tier2_high_escalates=bool(settings.tier2_high_escalates),
        )


def _fee_unsupported(market: VenueMarket) -> bool:
    fee = market.fee
    return fee.model == "none" or (fee.model == "poly_quadratic" and fee.exponent != 1)


def block_codes(
    rules: RulesCheckResult | None,
    pricing: PricingResult | None,
    market_a: VenueMarket | None,
    market_b: VenueMarket | None,
    config: RouterConfig,
    *,
    kill_switch: bool = False,
    data_missing: bool = False,
    rules_changed: bool = False,
    skew_seconds: float | None = None,
    book_age_s: float | None = None,
    mode: Mode = Mode.REPLAY,
) -> list[str]:
    """Every BLOCK row that fires (rows 1-16), in table order. Also re-run by the paper broker."""
    out: list[str] = []
    if kill_switch:
        out.append(R.KILL_SWITCH)
    if data_missing or rules is None or market_a is None or market_b is None:
        out.append(R.DATA_MISSING)
        return out  # nothing further can be evaluated without both markets and a verdict
    if any((m.status or "").lower() not in OPEN_STATUSES for m in (market_a, market_b)):
        out.append(R.MARKET_NOT_OPEN)
    if (
        rules_changed
        or rules.rules_sha256_a != market_a.rules_sha256
        or rules.rules_sha256_b != market_b.rules_sha256
    ):
        out.append(R.RULES_CHANGED)
    if rules.llm_error:
        out.append(R.LLM_ERROR)
    if rules.injection_flags:
        out.append(R.INJECTION_BLOCKED)
    if rules.quote_gate_failed:
        out.append(R.QUOTE_UNVERIFIED)
    if rules.label == PayoffLabel.INCOMPARABLE:
        out.append(R.LABEL_INCOMPARABLE)
    if _fee_unsupported(market_a) or _fee_unsupported(market_b):
        out.append(R.FEE_MODEL_UNSUPPORTED)
    skew = pricing.skew_seconds if pricing is not None else skew_seconds
    if skew is not None and skew > config.skew_max_s:
        out.append(R.SKEW_TOO_LARGE)
    if mode == Mode.LIVE and book_age_s is not None and book_age_s > config.book_max_age_s:
        out.append(R.BOOK_STALE)

    if pricing is None:
        # A priceable verdict with no pricing means an upstream gap: fail closed.
        if not out:
            out.append(R.DATA_MISSING)
        return out

    if R.CAP_EXHAUSTED in pricing.failures:
        out.append(R.CAP_EXHAUSTED)
    unfillable = pricing.yes_fill is None or pricing.no_fill is None
    trap = (
        rules.label in SUBSET_LABELS
        and pricing.trap_gap is not None
        and pricing.trap_gap > 0
        and (unfillable or pricing.net_profit_total <= 0)
    )
    if trap:
        out.append(R.SUBSET_TRAP_NEGATIVE_SAFE_EDGE)
    if pricing.depth_failure_is_slippage_or_shortfall:
        out.append(R.DEPTH_INSUFFICIENT)
    if pricing.net_profit_total <= 0 and not trap:
        out.append(R.EDGE_NOT_POSITIVE)
    if ZERO < pricing.net_edge_per_contract < config.min_net_edge and pricing.net_profit_total > 0:
        out.append(R.EDGE_BELOW_MIN)
    return out


def escalate_codes(
    rules: RulesCheckResult,
    pricing: PricingResult,
    market_a: VenueMarket,
    market_b: VenueMarket,
    config: RouterConfig,
) -> list[str]:
    """Every ESCALATE row that fires (rows 17-22 + §16), in table order."""
    out: list[str] = []
    if market_a.fee.verified is not True or market_b.fee.verified is not True:
        out.append(R.FEE_UNVERIFIED)
    if rules.label == PayoffLabel.AMBIGUOUS:
        out.append(R.LABEL_AMBIGUOUS)
    if rules.label in SUBSET_LABELS:
        out.append(R.LABEL_SUBSET)
    if config.tier2_high_escalates and any(d.severity == "high" for d in rules.tier2):
        out.append(R.TIER2_HIGH_RISK)
    series = (market_a.series_id or "").strip().upper()
    if not series or series not in {s.upper() for s in config.auto_series_allowlist}:
        out.append(R.SERIES_NOT_ALLOWLISTED)
    if pricing.gross_edge_per_contract >= config.wide_gap:
        out.append(R.WIDE_GAP)
    if (
        rules.label == PayoffLabel.EQUIVALENT_NORMAL
        and rules.decision_equiv_prob is not None
        and rules.decision_equiv_prob < config.decision_equiv_min
    ):
        out.append(R.LOW_DECISION_CONFIDENCE)
    return out


def route(
    rules: RulesCheckResult | None,
    pricing: PricingResult | None,
    market_a: VenueMarket | None,
    market_b: VenueMarket | None,
    gate: GateState | None,
    config: RouterConfig,
    *,
    kill_switch: bool = False,
    data_missing: bool = False,
    rules_changed: bool = False,
    skew_seconds: float | None = None,
    book_age_s: float | None = None,
    mode: Mode = Mode.REPLAY,
) -> tuple[Route, list[str]]:
    """(route, ordered reason codes). `gate` only sizes caps upstream; it never loosens a row here."""
    blocks = block_codes(
        rules, pricing, market_a, market_b, config,
        kill_switch=kill_switch, data_missing=data_missing, rules_changed=rules_changed,
        skew_seconds=skew_seconds, book_age_s=book_age_s, mode=mode,
    )
    if blocks:
        return Route.BLOCK, blocks
    escalations = escalate_codes(rules, pricing, market_a, market_b, config)
    if escalations:
        return Route.ESCALATE, escalations
    if rules.label == PayoffLabel.EQUIVALENT_NORMAL:
        return Route.AUTO, [R.ALL_CHECKS_PASSED]
    return Route.ESCALATE, [R.LABEL_AMBIGUOUS]  # unreachable by construction; never AUTO
