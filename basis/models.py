from __future__ import annotations
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Literal
from pydantic import BaseModel, Field

class Venue(str, Enum):
    KALSHI = "kalshi"
    POLYMARKET = "polymarket"

class Side(str, Enum):
    YES = "yes"
    NO = "no"

class Mode(str, Enum):
    LIVE = "live"
    REPLAY = "replay"

class Route(str, Enum):
    AUTO = "AUTO"
    ESCALATE = "ESCALATE"
    BLOCK = "BLOCK"

class PayoffLabel(str, Enum):
    EQUIVALENT_NORMAL = "EQUIVALENT_NORMAL"
    SUBSET_A_IN_B = "SUBSET_A_IN_B"      # A=1 => B=1 (Kalshi narrower than Polymarket)
    SUBSET_B_IN_A = "SUBSET_B_IN_A"      # B=1 => A=1 (Polymarket narrower than Kalshi)
    AMBIGUOUS = "AMBIGUOUS"              # Any Tier 1 dimension UNCLEAR (or source A/B_NARROWER)
    INCOMPARABLE = "INCOMPARABLE"

class Relation(str, Enum):
    SAME = "SAME"
    A_NARROWER = "A_NARROWER"
    B_NARROWER = "B_NARROWER"
    DIFFERENT = "DIFFERENT"
    UNCLEAR = "UNCLEAR"

class SamplingRegime(str, Enum):
    HAND_SEEDED_ILLUSTRATIVE = "HAND_SEEDED_ILLUSTRATIVE"
    IID_RANDOM = "IID_RANDOM"

class PriceLevel(BaseModel):
    price: Decimal
    size: Decimal

class LegQuote(BaseModel):
    venue: Venue
    market_id: str
    side: Side
    asks: list[PriceLevel]               # sorted ascending by price
    bids: list[PriceLevel]               # sorted descending by price
    fetched_at: datetime
    venue_ts: datetime | None = None
    mode: Mode
    synthetic: bool = False

class FeeParams(BaseModel):
    model: Literal["kalshi_quadratic", "poly_quadratic", "zero", "none"]
    rate: Decimal
    exponent: int = 1                    # Fail closed (model="none") if != 1 on Polymarket
    source: str                          # "series" | "gamma_feeSchedule" | "category_table" | "seed_override"
    verified: bool                       # False -> ESCALATE: FEE_UNVERIFIED

class VenueMarket(BaseModel):
    venue: Venue
    market_id: str
    event_id: str | None = None
    series_id: str | None = None         # Kalshi series_ticker (used for AUTO_SERIES_ALLOWLIST)
    title: str
    url: str | None = None
    status: str
    close_time: datetime | None = None
    expected_resolution_time: datetime | None = None
    rules_parts: dict[str, str]
    rules_text: str
    rules_sha256: str
    settlement_sources: list[dict] = Field(default_factory=list)
    contract_terms_url: str | None = None
    fee: FeeParams
    yes_token_id: str | None = None
    no_token_id: str | None = None
    protocol_version: str | None = None
    min_order_size: Decimal = Decimal("1")
    tick_size: Decimal | None = None
    raw: dict = Field(default_factory=dict)

class SeedPair(BaseModel):
    pair_id: str
    kalshi_ticker: str
    poly_market_id: str | None = None
    poly_slug: str | None = None
    category: str
    prelabel: PayoffLabel                # Committed BEFORE running verifier
    prelabel_note: str = ""
    poly_yes_outcome: str = "Yes"        # Case-insensitive match to Polymarket outcome (team name on sports)
    poly_fee_rate_override: Decimal | None = None
    regression_case: bool = False

class Quote(BaseModel):
    text: str
    source_field: str = ""
    verified: bool = False
    start: int | None = None
    end: int | None = None

class Tier1Finding(BaseModel):
    dimension: Literal["event_definition", "resolution_source", "cutoff_time"]
    relation: Relation
    quote_a: Quote
    quote_b: Quote
    explanation: str

class Tier2Disclosure(BaseModel):
    topic: Literal["postponement_cancellation", "oracle_dispute_governance"]
    differs: bool
    severity: Literal["low", "medium", "high"]
    quote_a: Quote | None = None
    quote_b: Quote | None = None
    summary: str

class RulesCheckResult(BaseModel):
    pair_id: str
    label: PayoffLabel
    ambiguous: bool
    quote_gate_failed: bool = False
    findings: list[Tier1Finding]
    tier2: list[Tier2Disclosure]
    injection_flags: list[str] = Field(default_factory=list)
    settlement_source_precheck: str = ""
    settlement_source_hard_conflict: bool = False
    rules_sha256_a: str
    rules_sha256_b: str
    model: str
    prompt_version: str
    llm_output_sha256: str
    llm_error: str | None = None
    decision_equiv_prob: float | None = None      # SPEC §16: Gemini Decision 1, live mode only
    decision_injection_prob: float | None = None
    decision_model: str | None = None
    contract_terms_pdf: Literal["unread"] = "unread"
    contract_terms_url: str | None = None
    checked_at: datetime

class LegFill(BaseModel):
    venue: Venue
    market_id: str
    side: Side
    contracts: Decimal
    vwap: Decimal
    cost: Decimal
    fee: Decimal
    levels_used: list[PriceLevel]
    depth_available: Decimal

class PricingResult(BaseModel):
    pair_id: str
    structure: Literal["equivalent_cheaper", "subset_safe"]
    contracts: Decimal
    yes_fill: LegFill | None
    no_fill: LegFill | None
    top_of_book_gap: Decimal
    gross_edge_per_contract: Decimal
    fees_total: Decimal
    carry_total: Decimal
    net_profit_total: Decimal
    net_edge_per_contract: Decimal
    capital_required: Decimal
    skew_seconds: float
    days_to_resolution: float
    depth_ok: bool                                      # Size-search feasibility: fills(Q), fills(Qs), stressed_edge > 0
    depth_failure_is_slippage_or_shortfall: bool        # Router Row 14 flag (computed in pricer; see §7)
    stress_contracts: Decimal
    stressed_edge: Decimal | None
    trap_gap: Decimal | None = None
    fee_sources: list[str] = Field(default_factory=list)
    failures: list[str] = Field(default_factory=list)

class GateState(BaseModel):
    n_audited: int
    k_false_equiv: int
    upper_bound_95: float
    break_even_rate: float
    sampling_regime: SamplingRegime = SamplingRegime.HAND_SEEDED_ILLUSTRATIVE
    stage: Literal["PILOT", "SCALED"]
    illustrative: bool = True

class Decision(BaseModel):
    decision_id: str
    pair_id: str
    event_id: str | None = None
    route: Route
    reasons: list[str]
    rules: RulesCheckResult
    pricing: PricingResult | None = None
    caps_applied: dict = Field(default_factory=dict)
    gate: GateState
    mode: Mode
    synthetic: bool = False
    snapshot_id: str = ""
    created_at: datetime

class ReviewItem(BaseModel):
    review_id: str
    decision_id: str
    pair_id: str
    status: Literal["PENDING", "APPROVED", "REJECTED"]
    can_approve_trade: bool
    resolved_dimensions: dict[str, Relation] = Field(default_factory=dict)
    reviewer_label: PayoffLabel | None = None
    reviewer_note: str = ""
    created_at: datetime
    resolved_at: datetime | None = None

class AuditRecord(BaseModel):
    audit_id: str
    decision_id: str                     # MUST reference a route == AUTO decision
    pair_id: str
    sampling_regime: SamplingRegime
    false_equivalence: bool
    auditor_note: str = ""
    created_at: datetime

class Precedent(BaseModel):
    precedent_id: str
    pair_id: str
    category: str
    title_a: str
    title_b: str
    human_label: PayoffLabel
    key_difference: str
    quotes: list[str]
    created_at: datetime

class PaperTrade(BaseModel):
    trade_id: str
    decision_id: str
    pair_id: str
    event_id: str | None = None
    approved_by: Literal["auto", "human"]
    yes_fill: LegFill
    no_fill: LegFill
    contracts: Decimal
    cost_total: Decimal
    fees_total: Decimal
    payout_if_normal: Decimal
    status: Literal["OPEN", "SETTLED"] = "OPEN"
    created_at: datetime
