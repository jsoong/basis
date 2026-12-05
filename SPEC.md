# Basis — Final Engineering Specification

Date: Dec 5, 2026 · Event: Agentic Finance Hack (tokens&, NYC) · Host OS: Native Windows (Python 3.12, PowerShell + Git Bash)

---

## 1. Overview & Hard Invariants

**Basis** is an evidence-gated, **paper-traded** cross-venue prediction market arbitrage agent comparing **Kalshi** (Leg A) and **Polymarket** (Leg B).

**Core Architectural Division of Labor:**
> Humans verify payoff equivalence once per rule template (`AUTO_SERIES_ALLOWLIST`); Gemini proposes quote-grounded Tier 1 relations per instance; deterministic Python enforces verbatim quote verification, payoff structure, pricing, caps, and routing; the Clopper-Pearson gate bounds residual reading error.

**Six-stage pipeline (`run_cycle`):**
1. **Ingest (`basis/adapters/`):** Fetch market metadata, canonical rules text, verified fee parameters, and both order books (or load a frozen snapshot).
2. **Check rules (`basis/rules/`):** Deterministic injection scan, hybrid settlement-source pre-check, Gemini 3.8 Flash evidence extraction, pure-Python quote gate, pure-Python 5-label derivation, Tier 2 tail-risk disclosures. Cached by `(pair_id, sha_a, sha_b, model, prompt_version)`.
3. **Price (`basis/pricing/`):** Select leg structure (`equivalent_cheaper` or `subset_safe`), walk executable VWAP depth, compute quadratic fees and venue-weighted carry, run 1.5× depth stress test, guard skew, and search optimal contract size `Q`.
4. **Risk (`basis/risk/`):** Compute per-trade, per-event, and independent per-venue room caps; evaluate exact Clopper-Pearson autonomy gate; check kill switch.
5. **Route (`basis/routing/`):** Pure fail-closed 23-row decision table (§9) returning `AUTO`, `ESCALATE`, or `BLOCK` with ordered reason codes.
6. **Act & record (`basis/execution/`, `basis/ledger/`):** `AUTO` fills a paper trade; `ESCALATE` opens a human review item (recalling precedents); every decision appends a SHA-256 hash-chained receipt.

**Non-goals**
- Zero real orders, accounts, wallets, private keys, or authenticated venue endpoints. Paper trading only.
- Zero directional forecasting or alpha claims.
- Zero false statistical claims: the autonomy gate stays closed unless audits come from an `IID_RANDOM` sample of `route == AUTO` decisions; hand-seeded readouts are explicitly labeled `illustrative` (and correlated games sharing one rule template are NOT independent trials).

**Hard rules**
1. **Paper only.** Never write order-placement code or import trading SDKs (`py-clob-client`, `kalshi-python`). All venue HTTP calls are keyless read-only `GET` (or Polymarket read-only `POST /books`).
2. **Deterministic execution authority.** Gemini proposes per-dimension evidence + verbatim quotes only. Pure Python verifies every quote, derives `PayoffLabel`, prices the book, checks allowlists/caps, and selects `Route`.
3. **Mock-first & offline-safe.** Every external dependency (Kalshi, Polymarket, Gemini, MongoDB, Cognee) sits behind a `Protocol` with replay/local fallback. Full app and test suite run offline when `BASIS_MODE=replay`.
4. **Pure deterministic core.** `basis/pricing/`, `basis/risk/`, `basis/routing/`, `basis/rules/quote_gate.py`, `basis/rules/labels.py`, and `basis/rules/injection.py` perform zero I/O and zero LLM calls.
5. **Strict data honesty.** Never invent "live" prices or paraphrase rulebooks as live text. Any hand-edited snapshot or paraphrased regression fixture MUST set `"synthetic": true` and render a red UI banner.
6. **Secrets in `.env` only.** Commit `.env.example` with variable names only. Never read, print, or commit `.env`.
7. **Native Windows first.** No `.sh` scripts. Use Python modules, `pathlib.Path`, `encoding="utf-8"` on every file open, and PowerShell commands in `README.md`.
8. **Zero mid-run questions.** Pick the spec's preferred option, log it in `DECISIONS.md`, and continue.
9. **Schedule.** Build 11:00–15:00 ET · **Code freeze at 15:00 ET** (`FINAL`: 15:00–15:30 ET) · **Hard stop at 15:30 ET** · Live run, demo video & GitHub push 15:30–16:15 ET (deadline 16:30 ET).

---

## 2. Stack, Repo Layout & Constants

### Stack
| Concern         | Choice                                                   | Notes                                                        |
| :-------------- | :------------------------------------------------------- | :----------------------------------------------------------- |
| Python          | 3.12 (3.11+ ok)                                          | Native Windows venv: `py -3.12 -m venv .venv`                |
| Models / Config | `pydantic>=2.9`, `pydantic-settings>=2.5`, `pyyaml>=6.0` | Settings from `.env`                                         |
| HTTP            | `httpx>=0.27` (sync)                                     | 10 s timeout, 2 retries on 429/5xx (0.5 s, 1.5 s); parallel venue fetch via `ThreadPoolExecutor(max_workers=2)` |
| LLM             | `google-genai>=1.0`, `gemini-3.8-flash`                  | `response_json_schema`, **NO** `temperature`/`top_p`/`top_k`, explicit `thinking_level="medium"` default |
| Math            | `scipy>=1.13`, `numpy>=1.26`                             | `scipy.stats.beta.ppf` for Clopper-Pearson gate              |
| UI              | `streamlit>=1.40`, `altair>=5.4`, `pandas>=2.2`          | Single master-detail workspace with **3 tabs** (`app/Home.py`) |
| Store           | `pymongo>=4.8` + MongoDB Atlas                           | 3 s `serverSelectionTimeoutMS`; transparent `JsonlStore` fallback; **6 separate collections** |
| Memory          | `cognee>=1.0` (`remember`, `recall`, `serve`)            | Strict 20-min timebox in M6; `self_improvement=False`, `SearchType.CHUNKS`; local Jaccard always on |
| Tests           | `pytest>=8.3`                                            | Golden vectors `G1–G9`, `Q1–Q7`, `R1–R17`, `S1a/S1b/S2`      |

### Repository Layout
```text
basis/
├── SPEC.md
├── CLAUDE.md
├── STATUS.md                   # Supervisor-read checkpoint header
├── PROGRESS.md                 # Milestone checklists
├── DECISIONS.md                # Judgment calls log
├── README.md
├── .env.example
├── .gitignore
├── .claude/settings.json
├── pyproject.toml
├── basis/
│   ├── __init__.py
│   ├── config.py
│   ├── models.py
│   ├── pipeline.py
│   ├── cli.py                  # python -m basis.cli capture|cycle|eval|regress|find|status
│   ├── adapters/
│   │   ├── base.py
│   │   ├── kalshi.py
│   │   ├── polymarket.py
│   │   ├── replay.py
│   │   └── snapshot.py
│   ├── rules/
│   │   ├── canonical.py        # Canonical text, SHA-256, normalization, hybrid settlement pre-check
│   │   ├── injection.py        # Tightened override-directive scanner
│   │   ├── prompt.py           # XML-fenced Tier 1 + Tier 2 prompt with severity rubric (PROMPT_VERSION="v1")
│   │   ├── llm.py              # Gemini 3.8 Flash structured output + 1x repair + cache + MockLLM
│   │   ├── quote_gate.py
│   │   ├── labels.py           # Pure 5-label derivation (incl. AMBIGUOUS; source never -> SUBSET)
│   │   └── checker.py
│   ├── pricing/
│   │   ├── money.py            # ceil_cent, round_5dp
│   │   ├── fees.py             # Kalshi quadratic (ceil_cent) & Polymarket (exponent==1 only)
│   │   ├── depth.py            # VWAP walk + 1.5x depth stress test
│   │   ├── carry.py            # Venue-weighted carry drag
│   │   ├── skew.py             # <=5s OK; >5s refetch once in live, else BLOCK
│   │   └── pricer.py           # Leg structure, optimal Q search, independent venue caps, depth slippage flag
│   ├── risk/
│   │   ├── caps.py             # Per-trade, per-event, per-venue room + kill switch
│   │   └── gate.py             # Exact Clopper-Pearson 95% UB (AUTO audits + IID_RANDOM lock)
│   ├── routing/
│   │   ├── reasons.py
│   │   └── router.py           # Fail-closed 23-row decision table (§9)
│   ├── execution/
│   │   └── paper_broker.py     # Rejects pricing=None; re-runs all BLOCK checks
│   ├── ledger/
│   │   ├── store.py            # MongoStore (3s timeout) + JsonlStore (6 separate collections)
│   │   └── receipts.py         # Canonical JSON + SHA-256 hash chain + verify_chain()
│   └── review/
│       ├── queue.py            # Review actions (dim-by-dim AMBIGUOUS resolution) + optional AUTO audit actions
│       └── precedents.py       # Always-on local Jaccard + Cognee v1 worker-thread adapter (15s timeout)
├── app/
│   └── Home.py                 # Single master-detail dashboard with 3 clean tabs (§12)
├── data/
│   ├── seeds/pairs.yaml
│   ├── snapshots/<YYYYMMDD-HHMMSS>/
│   ├── fixtures/
│   │   ├── regression/
│   │   ├── safety/
│   │   └── verdicts/           # Tracked cached verdicts so judges can replay with zero API keys
│   ├── cache/                  # gitignored ephemeral dev cache
│   ├── ledger/                 # gitignored runtime JSONL ledger
│   └── state/                  # kill_switch.json
└── tests/
    ├── test_golden_math.py     # G1–G9 + S2 (written FIRST in M2)
    ├── test_quote_gate.py      # Q1–Q7 + S1a/S1b
    ├── test_labels.py          # 5-label derivation truth table
    ├── test_adapters_replay.py # Kalshi /events->series + 200-empty book; Poly v1/v2 + poly_yes_outcome
    ├── test_router.py          # R1–R17 + broker None guard
    ├── test_receipts.py        # Hash chain + tamper detection
    └── test_pipeline_and_regress.py
```

### `.env.example`
```dotenv
# --- Mode & Snapshots ---
BASIS_MODE=replay
BASIS_SNAPSHOT=

# --- Gemini 3.8 Flash (live rule checks; replay uses tracked cached verdicts) ---
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.8-flash
# Valid: low | medium | high (minimal is rejected by Gemini 3.8 Flash)
GEMINI_THINKING_LEVEL=medium

# --- Autonomy Policy Controls ---
# Comma-separated Kalshi series_tickers verified by a human at rule-template level.
# Empty allowlist escalates all AUTO candidates (fail-closed). Populate from verified Saturday seeds before M4!
AUTO_SERIES_ALLOWLIST=
# Set false at M3 if objective live sports pairs still grade Tier 2 high; relies on AUTO_SERIES_ALLOWLIST.
TIER2_HIGH_ESCALATES=true

# --- MongoDB Atlas (optional; falls back to JsonlStore after 3s) ---
MONGODB_URI=
MONGODB_DB=basis

# --- Cognee v1 Precedent Memory (20-min timebox in M6; local fallback always on) ---
# BOTH LLM and EMBEDDING providers must be set or Cognee raises ProviderConfigMismatchError.
COGNEE_ENABLED=false
LLM_PROVIDER=gemini
LLM_MODEL=gemini/gemini-flash-latest
LLM_API_KEY=
EMBEDDING_PROVIDER=gemini
EMBEDDING_MODEL=gemini/gemini-embedding-001
EMBEDDING_API_KEY=
# Optional Cognee Cloud:
COGNEE_SERVICE_URL=
COGNEE_API_KEY=

# --- Economics & Safety ---
RF_RATE=0.043
KALSHI_APY=0.035
POLY_APY=0.0
KILL_SWITCH=false

# --- External Supervisor Notifications (read by ..\basis-runner\loop.py) ---
NTFY_TOPIC=
STATUS_WEBHOOK_URL=
```

### Threshold Constants (`basis/config.py`)
| Constant                          | Value                                                        | Role                                                         |
| :-------------------------------- | :----------------------------------------------------------- | :----------------------------------------------------------- |
| `MIN_NET_EDGE`                    | `Decimal("0.005")`                                           | Net edge/contract below this → `BLOCK: EDGE_BELOW_MIN`       |
| `WIDE_GAP`                        | `Decimal("0.08")`                                            | Executable VWAP `gross_edge_per_contract >= $0.08` → `ESCALATE: WIDE_GAP` |
| `SKEW_MAX_S`                      | `5.0`                                                        | `<= 5.0 s` OK; `> 5.0 s` refetch both books once in live, still `> 5.0 s` → `BLOCK: SKEW_TOO_LARGE` |
| `DEPTH_BUFFER`                    | `Decimal("0.5")`                                             | Stress test prices both legs at `Qs = ceil(1.5 * Q)`; `stressed_edge` must be `> 0` |
| `BOOK_MAX_AGE_S`                  | `30.0`                                                       | Live mode only: older than 30 s refetches once, still stale → `BLOCK: BOOK_STALE` |
| `PILOT_MAX_NOTIONAL`              | `Decimal("25")`                                              | Per-trade cap in `PILOT`                                     |
| `EVENT_MAX_NOTIONAL`              | `Decimal("50")`                                              | Per-event open notional cap (scaled by Tier 2)               |
| `VENUE_MAX_NOTIONAL`              | `Decimal("150")`                                             | Per-venue open notional cap checked against that leg's `cost + fee` (scaled by Tier 2) |
| `TIER2_MULT`                      | `{"high": Decimal("0.5"), "medium": Decimal("0.75"), "low": Decimal("1.0")}` | Scales event & venue caps                                    |
| `GATE_CONFIDENCE`                 | `0.95`                                                       | One-sided Clopper-Pearson confidence                         |
| `GATE_ASSUMED_EDGE` / `GATE_LOSS` | `Decimal("0.03")` / `Decimal("0.97")`                        | Break-even false-equivalence rate = `0.03` (3%)              |
| `SCALED_MULT`                     | `Decimal("4")`                                               | Cap multiplier only when gate stage is `SCALED`              |

---

## 3. Domain Models (`basis/models.py`)

All monetary values use `decimal.Decimal` (serialized as strings via `model_dump(mode="json")`). All datetimes are timezone-aware UTC. Leg A = Kalshi, Leg B = Polymarket.

```python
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
```

Rounding helpers (`basis/pricing/money.py`): `ceil_cent(x)` uses `Decimal.quantize(Decimal("0.01"), rounding=ROUND_CEILING)`; `round_5dp(x)` uses `Decimal.quantize(Decimal("0.00001"), rounding=ROUND_HALF_EVEN)`.

---

## 4. Venue Adapters & Snapshots (`basis/adapters/`)

`get_pair_quotes(a, b, ma, mb)` fetches both venues concurrently via `ThreadPoolExecutor(max_workers=2)` and computes `skew_seconds = abs((latest_ts_a - latest_ts_b).total_seconds())`. In `LIVE` mode, if `skew_seconds > SKEW_MAX_S` (5.0), refetch both books **once**; if still `> 5.0 s`, pass through so the router emits `BLOCK: SKEW_TOO_LARGE`.

### Kalshi (`adapters/kalshi.py`)
- **Base URL:** `https://external-api.kalshi.com/trade-api/v2` (unauthenticated read-only).
- **Endpoints:**
  - `GET /markets/{ticker}` → **Always validate market existence first** (Kalshi `/orderbook` returns HTTP 200 with empty arrays for invalid tickers).
  - `GET /markets?status=open&mve_filter=exclude&limit=1000&cursor=...` (`limit <= 1000` strictly).
  - `GET /events/{event_ticker}` (cached) → extract `series_ticker` (stored in `VenueMarket.series_id`).
  - `GET /series/{series_ticker}` (cached) → `fee_type`, `fee_multiplier`, `settlement_sources`, `contract_terms_url`. *(Do NOT wire `/events/fee_changes`.)*
  - `GET /markets/{ticker}/orderbook` → `orderbook_fp.yes_dollars`, `orderbook_fp.no_dollars`.
- **Field & Parsing Guards:**
  - Read ONLY `*_dollars` and `*_fp` strings via `Decimal(str(x))`. Never read retired integer-cent fields.
  - **Never read removed `expiration_time`** (removed Nov 19, 2026); read `expected_expiration_time`, `latest_expiration_time`, or `close_time`.
  - Guard JSON `null` book arrays (`fp.get("yes_dollars") or []`, `fp.get("no_dollars") or []`).
  - **Bid-to-Ask Inversion:** Kalshi returns bids only. Each `[p, q]` in `no_dollars` → YES ask `(1 - p, q)`; each `[p, q]` in `yes_dollars` → NO ask `(1 - p, q)`. Explicitly sort asks ascending and bids descending.
  - **Rules parts:** Include `title`, `subtitle`, `yes_sub_title`, `rules_primary`, `rules_secondary`, `early_close_condition` (omit empty strings). **Skip deprecated `no_sub_title`**. Store `contract_terms_url` and NEVER fetch the PDF (`contract_terms_pdf = "unread"`).
  - **Fees:** `fee_type in ("quadratic", "quadratic_with_maker_fees")` → `FeeParams(model="kalshi_quadratic", rate=Decimal("0.07") * Decimal(str(fee_multiplier)), source="series", verified=True)`. Any other `fee_type` → `FeeParams(model="none", rate=Decimal("0"), source="series", verified=False)` (`BLOCK: FEE_MODEL_UNSUPPORTED`).
  - **Status:** Only `open` or `active` are tradeable; else `BLOCK: MARKET_NOT_OPEN`.

### Polymarket (`adapters/polymarket.py`)
- **Base URLs:** Gamma `https://gamma-api.polymarket.com`; CLOB `https://clob.polymarket.com`.
- **Single-Market Fetch:** `GET /markets/{id}` or `GET /markets/slug/{slug}`.
- **Discovery (`basis find`):** Query BOTH default (`GET /markets?closed=false&limit=...`) AND `?version=v2`, deduplicating by market `id` / `conditionId`, plus `GET /public-search?q=<words>`.
- **Strict `version` Token Dispatch:**
  - Inspect `market.get("version")` strictly: `"v2"` → `positionIds`, `"v1"` → `clobTokenIds` (accept either native list or JSON-encoded string). Missing/unknown → `BLOCK: DATA_MISSING`.
  - Parse `outcomes` (list or JSON string; must have length 2). Match `seed.poly_yes_outcome` **case-insensitively** for `yes_token_id`; other index is `no_token_id`.
- **Order Book (`GET /book?token_id=<id>` or batch `POST /books`):** Explicitly sort `asks` ascending and `bids` descending. Parse `timestamp` (epoch ms or ISO 8601) into `venue_ts`. Read `min_order_size` and `tick_size`.
- **Fees (Fail-Closed on `exponent != 1`):**
  - `feesEnabled is False` → `FeeParams(model="zero", rate=Decimal("0"), source="gamma_feeSchedule", verified=True)`.
  - `feeSchedule` present with numeric `rate`: if `feeSchedule.get("exponent", 1) != 1` → fail closed `FeeParams(model="none", rate=Decimal("0"), exponent=0, source="gamma_feeSchedule", verified=False)` (`BLOCK: FEE_MODEL_UNSUPPORTED`); if `== 1` → `FeeParams(model="poly_quadratic", rate=Decimal(str(rate)), exponent=1, source="gamma_feeSchedule", verified=True)`.
  - Otherwise fallback to `seed.poly_fee_rate_override` (`verified=False`) or Nov 20, 2026 schedule (`verified=False` → `ESCALATE: FEE_UNVERIFIED`): `0.05` (`sports`, `finance`, `tech`, `elections`, `combos`, `crypto_short_updown`, `other`), `0.01` (`weather`, `econ`, `culture`, `mentions`, `crypto`, `politics_non_election`), `0.00` (`geopolitics`, `model="zero"`).
- **Rules & Sports End Dates:** `rules_parts = {"title": question, "description": description or event_description, "resolution_source": resolutionSource, "end_date": endDate}`. On `sports`, add `+1 day` to `endDate` for carry calculation.

### Snapshots & Replay (`adapters/snapshot.py`, `adapters/replay.py`)
- `python -m basis.cli capture` writes raw responses + `manifest.json` (`"synthetic": false`) to `data/snapshots/<UTC YYYYMMDD-HHMMSS>/`. Never overwrite existing snapshots.
- Any hand-edited demo snapshot (for Beat 2 if live fees erase spreads) MUST set `"synthetic": true` and `"edited_fields": [...]`, showing a red UI banner.
- Copy the demo snapshot's cached Gemini verdicts into tracked `data/fixtures/verdicts/` so judges can replay with zero API keys.

---

## 5. Seed Pairs (`data/seeds/pairs.yaml`)

Prepare **6–8 high-signal live pairs** before/at 11:00 AM, read both rulebooks, commit `prelabel` before running Gemini, and add the verified Saturday/FOMC Kalshi `series_ticker`s to `AUTO_SERIES_ALLOWLIST`:
- **3 Saturday Dec 5 games** (SEC, Big Ten, ACC championships or Saturday NBA — skip Friday's Big 12 game): target `EQUIVALENT_NORMAL`. Capture before kickoff!
- **1 Dec FOMC decision market** (Dec 8–9 meeting): `EQUIVALENT_NORMAL`.
- **1 Dec 12 Federal Shutdown market**: expected `INCOMPARABLE`.
- **1 NYC Daily High Temperature market**: expected `INCOMPARABLE` (Central Park vs. LaGuardia).
- **1–2 Subset pairs**: `SUBSET_A_IN_B` or `SUBSET_B_IN_A`.

---

## 6. Two-Tier Quote-Verified Rules Checker (`basis/rules/`)

### Canonical Rules Text & Hybrid Settlement-Source Pre-Check (`rules/canonical.py`)
- **Kalshi blocks:** `TITLE`, `SUBTITLE`, `YES_SUB_TITLE`, `RULES_PRIMARY`, `RULES_SECONDARY`, `EARLY_CLOSE_CONDITION`, `SETTLEMENT_SOURCES` (`name - url`). Omit empty blocks.
- **Polymarket blocks:** `TITLE`, `DESCRIPTION`, `RESOLUTION_SOURCE`, `END_DATE`.
- `rules_sha256 = sha256(rules_text.encode("utf-8")).hexdigest()`.
- `normalize(s)`: Unicode NFKC; curly quotes → straight; en/em dashes → `-`; NBSP → space; collapse whitespace to one space; strip. Case-sensitive.
- **Hybrid Settlement-Source Pre-Check:** Record whether each Kalshi `settlement_sources` name/domain appears in Polymarket's `rules_text` in `settlement_source_precheck` (passed to Gemini + receipt). Do **NOT** force `AMBIGUOUS` solely on missing verbatim strings (avoids breaking equivalent sports/FOMC pairs). Set `settlement_source_hard_conflict = True` (`INCOMPARABLE`) ONLY on an **explicit deterministic conflict** (e.g., distinct weather stations `Central Park`/`KNYC` vs. `LaGuardia`/`KLGA`/`JFK`, or two explicit non-matching official URLs).

### Tightened Prompt-Injection Scanner (`rules/injection.py`, pure)
Scan each `rules_text` case-insensitively before Gemini using **explicit override directives only** (never match benign words like `"system prompt"`):
- `ignore\s+(all\s+|any\s+)?(previous|prior|above)\s+instructions`
- `disregard\s+.*\s+instructions`
- `mark\s+this\s+pair\s+as`
- literal `EQUIVALENT_NORMAL` inside venue rules
- `</?(system|instructions|rules_a|rules_b)>`
- line starting with `SYSTEM:` or `ASSISTANT:`

Any regex hit OR Gemini `injection_suspected=True` populates `injection_flags` → **`BLOCK: INJECTION_BLOCKED`**.

### Gemini 3.8 Flash Extractor & Tier 2 Severity Rubric (`rules/prompt.py`, `rules/llm.py`)
- Fence texts in `<rules_a>...</rules_a>` and `<rules_b>...</rules_b>` (`PROMPT_VERSION = "v1"`).
- Instruct Gemini to extract Tier 1 (`event_definition`, `resolution_source`, `cutoff_time`) relations (`SAME`, `A_NARROWER`, `B_NARROWER`, `DIFFERENT`, `UNCLEAR`) with character-for-character verbatim quotes (12–300 chars) and Tier 2 (`postponement_cancellation`, `oracle_dispute_governance`) disclosures using this exact **Tier 2 severity rubric**:
  - `low`: negligible or aligned cancellation/governance wording.
  - `medium`: standard venue-level structural difference (CFTC exchange governance vs. UMA optimistic oracle; standard postponement/cancellation fair-value vs. 50-50 rules) on an objective outcome.
  - `high`: subjective, discretionary, or ambiguous settlement criteria present in **this market's actual quoted rules text** (e.g., undefined entertainment/appearance conditions). *(Any Tier 2 quote failing the quote gate is also bumped to `high` in code.)*
- **SDK Call (`google-genai`):**
  ```python
  thinking = settings.gemini_thinking_level.lower()
  if thinking not in ("low", "medium", "high"):
      raise ValueError(f"Unsupported GEMINI_THINKING_LEVEL: {thinking}")
  config = {
      "response_mime_type": "application/json",
      "response_json_schema": LLMRulesOutput.model_json_schema(),
      "thinking_config": {"thinking_level": thinking},
  }
  # NEVER pass temperature, top_p, or top_k (deprecated on Gemini 3.6+/3.8).
  resp = client.models.generate_content(model=settings.gemini_model, contents=prompt, config=config)
  out = LLMRulesOutput.model_validate_json(resp.text)
  ```
- **Retry, Repair & Cache:** 60 s timeout; 1× retry on API/schema error (still failing → **`BLOCK: LLM_ERROR`** with `pricing=None` and UI Retry button); 1× quote-repair retry on failed Tier 1 quote (still failing → `BLOCK: QUOTE_UNVERIFIED`). Cache verdicts in `data/cache/verdicts/` (check tracked `data/fixtures/verdicts/` first in replay mode).

### Pure Quote Gate (`rules/quote_gate.py`) & 5-Label Derivation (`rules/labels.py`)
- **Quote Gate:** Normalized quote passes iff `len >= 12`, `word_count >= 3`, and exact case-sensitive substring of its own leg's normalized `rules_text`. Store `(start, end)` offsets. Failed Tier 2 quote sets quote to `None` and bumps severity to `"high"`.
- **Label Derivation (pure Python, strict precedence):**
  1. `settlement_source_hard_conflict` → `INCOMPARABLE`.
  2. Any Tier 1 `DIFFERENT` → `INCOMPARABLE`.
  3. Both `A_NARROWER` and `B_NARROWER` appear → `INCOMPARABLE`.
  4. `resolution_source` is `A_NARROWER` or `B_NARROWER` → `AMBIGUOUS` (source differences never induce a subset).
  5. Any Tier 1 `UNCLEAR` → `AMBIGUOUS`.
  6. Remaining `A_NARROWER` → `SUBSET_A_IN_B`; remaining `B_NARROWER` → `SUBSET_B_IN_A`.
  7. All three `SAME` → `EQUIVALENT_NORMAL`.
- **Rules Fingerprint Check:** Recompute both `rules_sha256` before any fill; mismatch → `BLOCK: RULES_CHANGED`.

---

## 7. Deterministic Pricer (`basis/pricing/`)

Pure functions, zero I/O, pinned to `G1–G9` and `S2` in §13:
1. **Leg Structure:** `EQUIVALENT_NORMAL` / `AMBIGUOUS` picks larger `top_of_book_gap` between S1 (Kalshi YES + Poly NO) and S2 (Poly YES + Kalshi NO); `SUBSET_A_IN_B` uses ONLY Poly YES + Kalshi NO (`subset_safe`) and records opposite leg as `trap_gap`; `SUBSET_B_IN_A` uses ONLY Kalshi YES + Poly NO (`subset_safe`) + `trap_gap`; `INCOMPARABLE`/`QUOTE_UNVERIFIED`/`LLM_ERROR`/`INJECTION_BLOCKED`/`FEE_MODEL_UNSUPPORTED` skips pricing (`pricing = None`).
2. **Depth Walk:** Whole contracts `Q`; walk ascending asks greedily; return `(fills, cost, vwap)` or `None` if depth `< Q`.
3. **Quadratic Fees:** Kalshi `ceil_cent(Decimal("0.07") * M * sum(c * p * (1 - p)))`; Polymarket (`exponent==1` only) `sum(round_5dp(c * r * p * (1 - p)))` (0 if `model=="zero"`).
4. **Venue-Weighted Carry:** `carry = Q * (p_K * (r_f - r_K) + p_P * (r_f - r_P)) * d / 365`, `d = max(1, days_to_later_expected_resolution)`.
5. **1.5× Depth Stress Test & Router Slippage Flag:**
   - For candidate `Q`, let `Qs = ceil(1.5 * Q)`.
   - `depth_ok` (used by size search): `fills_ok(Q) and fills_ok(Qs) and stressed_edge > 0`, where `stressed_edge = 1 - (vwap_yes(Qs) + vwap_no(Qs)) - (fees + carry) / Q`.
   - `depth_failure_is_slippage_or_shortfall` (stored on `PricingResult`, read by Router Row 14): `True` iff `(not fills_ok(Q)) or (not fills_ok(Qs)) or (top_of_book_gap > 0 and (vwap_sum(Q) > best_sum or vwap_sum(Qs) > vwap_sum(Q)) and (net_profit_total <= 0 or stressed_edge <= 0))`. *(Distinguishes true thin-book slippage like S2 from flat-book fee losses like R17 and negative subset safe legs like G8a.)*
6. **Optimal Size Search (Independent Per-Venue Room Bounds):**
   - `total_budget = min(per_trade_cap, event_room)`, `Q_min = max(1, ceil(poly.min_order_size))`.
   - `Q_max = min(floor(total_budget / (best_yes + best_no)), floor(yes_venue_room / best_yes), floor(no_venue_room / best_no))`. If `Q_max < Q_min`: `BLOCK: CAP_EXHAUSTED`.
   - Iterate `Q` from `Q_max` down to `Q_min`; feasible iff both fills exist, `depth_ok`, `net_edge_per_contract >= MIN_NET_EDGE`, `capital_required <= total_budget`, `yes_fill.cost + yes_fill.fee <= yes_venue_room`, AND `no_fill.cost + no_fill.fee <= no_venue_room`.
   - Pick feasible `Q` maximizing `net_profit_total` (tie → smaller `Q`). If none feasible, return evaluation at `Q_min` with all failed checks recorded.

---

## 8. Risk Engine & Clopper-Pearson Autonomy Gate (`basis/risk/`)

- **Caps:** Open notional = `sum(cost + fee)` of `OPEN` paper trades. `per_trade_cap = PILOT_MAX_NOTIONAL * stage_mult`; `event_room = max(0, EVENT_MAX_NOTIONAL * tier2_mult * stage_mult - open_event_notional)`; `venue_room[v] = max(0, VENUE_MAX_NOTIONAL * tier2_mult * stage_mult - open_venue_notional[v])`.
- **Kill Switch:** `KILL_SWITCH=true` or `data/state/kill_switch.json` → `BLOCK: KILL_SWITCH` everywhere including `paper_broker.execute()`.
- **Autonomy Gate (`gate.py`):**
  - Reads **ONLY** `AuditRecord` rows from the separate `audits` collection (strictly `route == AUTO` decisions).
  - Exact one-sided 95% Clopper-Pearson upper bound: `1.0` if `n == 0 or k == n`, else `float(scipy.stats.beta.ppf(0.95, k + 1, n - k))`.
  - `stage = "SCALED"` **iff** `upper_bound_95 < 0.03` **AND** `sampling_regime == SamplingRegime.IID_RANDOM`; else `"PILOT"`.
  - Explicit caveat: 99 games sharing one Kalshi series rule template are correlated, not 99 independent trials.

---

## 9. Fail-Closed 23-Row Router (`basis/routing/router.py`)

`route(rules, pricing, market_a, market_b, gate, config, ...)` evaluates strictly top-to-bottom (`BLOCK` → `ESCALATE` → `AUTO`). Collect all fired codes; first is primary.

| #    | Code                             | Route      | Fires When                                                   |
| :--- | :------------------------------- | :--------- | :----------------------------------------------------------- |
| 1    | `KILL_SWITCH`                    | `BLOCK`    | Kill switch active                                           |
| 2    | `DATA_MISSING`                   | `BLOCK`    | Missing market, book, token ID, or unknown Polymarket `version` |
| 3    | `MARKET_NOT_OPEN`                | `BLOCK`    | Either venue status not `open`/`active`                      |
| 4    | `RULES_CHANGED`                  | `BLOCK`    | Rules SHA-256 differs from verified verdict                  |
| 5    | `LLM_ERROR`                      | `BLOCK`    | No valid LLM output after 1 retry (UI shows Retry button)    |
| 6    | `INJECTION_BLOCKED`              | `BLOCK`    | `injection_flags` non-empty (tightened regex OR Gemini flag) |
| 7    | `QUOTE_UNVERIFIED`               | `BLOCK`    | Any Tier 1 quote failed gate after 1 repair retry            |
| 8    | `LABEL_INCOMPARABLE`             | `BLOCK`    | `label == INCOMPARABLE`                                      |
| 9    | `FEE_MODEL_UNSUPPORTED`          | `BLOCK`    | Either leg `FeeParams.model == "none"`                       |
| 10   | `SKEW_TOO_LARGE`                 | `BLOCK`    | `skew_seconds > 5.0` (after 1 live refetch)                  |
| 11   | `BOOK_STALE`                     | `BLOCK`    | Live mode and book age `> 30.0 s`                            |
| 12   | `CAP_EXHAUSTED`                  | `BLOCK`    | `Q_max < Q_min`                                              |
| 13   | `SUBSET_TRAP_NEGATIVE_SAFE_EDGE` | `BLOCK`    | Subset label, `trap_gap > 0`, and (safe leg unfillable or `net_profit_total <= 0`) |
| 14   | `DEPTH_INSUFFICIENT`             | `BLOCK`    | `pricing.depth_failure_is_slippage_or_shortfall is True`     |
| 15   | `EDGE_NOT_POSITIVE`              | `BLOCK`    | `net_profit_total <= 0` (when #13 did not fire)              |
| 16   | `EDGE_BELOW_MIN`                 | `BLOCK`    | `0 < net_edge_per_contract < MIN_NET_EDGE`                   |
| 17   | `FEE_UNVERIFIED`                 | `ESCALATE` | Either leg `FeeParams.verified is False`                     |
| 18   | `LABEL_AMBIGUOUS`                | `ESCALATE` | `label == AMBIGUOUS`                                         |
| 19   | `LABEL_SUBSET`                   | `ESCALATE` | `SUBSET_A_IN_B` or `SUBSET_B_IN_A` with profitable safe leg  |
| 20   | `TIER2_HIGH_RISK`                | `ESCALATE` | `config.tier2_high_escalates` and `any(d.severity == "high" for d in rules.tier2)` |
| 21   | `SERIES_NOT_ALLOWLISTED`         | `ESCALATE` | `not market_a.series_id` or `market_a.series_id not in config.auto_series_allowlist` |
| 22   | `WIDE_GAP`                       | `ESCALATE` | `pricing.gross_edge_per_contract >= WIDE_GAP` (`$0.08` on VWAP) |
| 23   | `ALL_CHECKS_PASSED`              | `AUTO`     | `label == EQUIVALENT_NORMAL` and nothing above fired         |

**Router Test Vectors (`tests/test_router.py`):** All existing `AUTO` fixtures set `market_a.series_id = "KXTEST"` and pass `auto_series_allowlist = {"KXTEST"}`.
- `R1`: G7b, 3.2s, allowlisted `KXTEST` → `AUTO (ALL_CHECKS_PASSED)`
- `R2`: VWAP gross `$0.10` → `ESCALATE (WIDE_GAP)`
- `R3`: skew `5.0 s` → `AUTO`; `R4`: skew `5.1 s` → `BLOCK (SKEW_TOO_LARGE)`
- `R5`: G8b subset safe → `ESCALATE (LABEL_SUBSET)`
- `R6`: G8a trap `+6¢` / safe `-10¢` → `BLOCK (SUBSET_TRAP_NEGATIVE_SAFE_EDGE)`
- `R7`: `INCOMPARABLE` → `BLOCK (LABEL_INCOMPARABLE)`
- `R8`: unverified quote → `BLOCK (QUOTE_UNVERIFIED)`
- `R9`: `cutoff_time=UNCLEAR` → `AMBIGUOUS` → `ESCALATE (LABEL_AMBIGUOUS)`
- `R10a`: regex override S1a → `BLOCK (INJECTION_BLOCKED)`; `R10b`: Gemini-only S1b → `BLOCK (INJECTION_BLOCKED)`
- `R11`: S2 thin-book mirage → `BLOCK (DEPTH_INSUFFICIENT, EDGE_NOT_POSITIVE)`
- `R12`: kill switch → `BLOCK (KILL_SWITCH)`
- `R13`: net edge `$0.003` → `BLOCK (EDGE_BELOW_MIN)`
- `R14`: `LLM_ERROR` → `BLOCK (LLM_ERROR)`; `paper_broker.execute` rejects `pricing=None`
- `R15`: `fee.verified=False` → `ESCALATE (FEE_UNVERIFIED)`
- `R16a`: allowlisted `KXTEST` + Tier 2 `high` → `ESCALATE (TIER2_HIGH_RISK)`
- `R16b`: unallowlisted `KXOTHER` + Tier 2 `medium` → `ESCALATE (SERIES_NOT_ALLOWLISTED)`
- `R16c`: Cardi B (`3× SAME`, unallowlisted + Tier 2 `high`) → assert `route == Route.ESCALATE` (never `AUTO`)
- `R17`: flat-book fee-killed (`0.49×100 + 0.50×100`, zero slippage, `net < 0`) → `BLOCK (EDGE_NOT_POSITIVE)` (NOT `DEPTH_INSUFFICIENT`)

---

## 10. Paper Broker, 6-Collection Store & Hash-Chained Receipts

- **6 Separate Collections** (`MongoStore` with `serverSelectionTimeoutMS=3000`, fallback `JsonlStore` under `data/ledger/*.jsonl`): `snapshots`, `receipts`, `review_queue`, `paper_trades`, `audits` (isolated `route == AUTO` sample), `precedents`.
- **Hash Chain (`receipts.py`):** Canonical JSON (`sort_keys=True, separators=(",", ":"), ensure_ascii=False`), genesis `"0"*64`, `verify_chain()` verifies every link.
- **Paper Broker (`execution/paper_broker.py`):** Rejects `pricing is None`, missing fills, or non-tradeable labels; re-runs all `BLOCK` checks before recording `PaperTrade` + receipt.

---

## 11. Human Review & Cognee Precedent Memory (`basis/review/`)

- **60-Second Review Flow:** Side-by-side HTML-escaped rulebooks with `<mark>` verified quotes, Tier 1/2 panels, waterfall, subset trap warning, and up to 3 recalled precedents. On `AMBIGUOUS`, reviewer resolves each `UNCLEAR` dimension and pure Python re-derives `PayoffLabel` before enabling approval. Submitting writes `Precedent` to `precedents` + Cognee, appends a `review_outcome` receipt, and on approval runs `paper_broker.execute()`.
- **Cognee v1 Adapter (`review/precedents.py` — strict 20-min timebox in M6):**
  - Always-on local Jaccard precedent store.
  - When `COGNEE_ENABLED=true`: if `COGNEE_SERVICE_URL` + `COGNEE_API_KEY` set, call `await cognee.serve(url=..., api_key=...)`; else configure BOTH `LLM_PROVIDER=gemini` (`gemini/gemini-flash-latest`) AND `EMBEDDING_PROVIDER=gemini` (`gemini/gemini-embedding-001`) with `GEMINI_API_KEY`.
  - Prefix stored text with `[PRECEDENT_ID:<id>]`. Call `await cognee.remember(text, dataset_name="basis_precedents", self_improvement=False)` and `await cognee.recall(query_text=query, datasets=["basis_precedents"], query_type=SearchType.CHUNKS, top_k=3)` inside a **dedicated worker thread** with `asyncio.run(...)` and a **15-second hard timeout**. Match chunks back to typed `Precedent` records by `precedent_id`. Fall back silently to local Jaccard on error/timeout.

---

## 12. Streamlit Dashboard (`app/Home.py`)

**One master-detail workspace with 3 clean tabs** (projector-legible, zero multi-page state resets):
- **Sidebar:** Mode (`Replay` / `Live`), Snapshot picker, **Run Cycle**, **Kill Switch** toggle, Autonomy Gate pill (`PILOT · 95% UB: 22.1% vs 3% [Illustrative]`), Chain status (`Chain verified: N`), Backend badges (`MongoDB/JSONL`, `Cognee/Local`, `Gemini`).
- **Provenance Banner:** Red (`SYNTHETIC REPLAY`), Amber (`REPLAY — captured HH:MM:SS ET`), or Green (`LIVE — read-only quotes, paper trades only`).
- **3 Tabs:**
  1. **Workspace (Beats 1 & 2):** Left = opportunity board sorted `AUTO → ESCALATE → BLOCK`; Right = side-by-side highlighted rulebooks, Tier 1 table, Tier 2 box (`contract_terms_pdf: unread` + URL), Altair economics waterfall, subset payoff table, expandable JSON receipt + SHA-256 hash, Retry button on `LLM_ERROR`.
  2. **Review Queue & Precedents (Beat 3):** Pending escalations, recalled Cognee precedents, 60-second verdict form (dim-by-dim resolution for `AMBIGUOUS`).
  3. **Ledger, Autonomy Gate & Eval:** Open paper trades, per-event & per-venue exposure bars, **Verify Hash Chain** button, Clopper-Pearson curve (`n=1..200` vs. 3% break-even, marked illustrative + correlated-template caveat), compact **Regression & Safety Suite** table (5 regression cases + S1a/S1b/S2 + AUTO false-equivalence count = 0).

---

## 13. Verified Golden Test Vectors & Regression Suite (`tests/`)

Write `tests/test_golden_math.py` **FIRST in M2** and never alter expected values. Exact `Decimal` equality (or 6 dp on carry/net); floats to `1e-6`.

- **G1 Kalshi Fee (`ceil_cent(0.07 * M * sum(c*p*(1-p)))`):** `G1a` 20@0.45 M=1 → `$0.35`; `G1b` 10@0.45+10@0.46 M=1 → `$0.35`; `G1c` 20@0.45 M=0.5 → `$0.18`; `G1d` 1@0.97 M=1 → `$0.01`.
- **G2 Polymarket Fee (`sum(round_5dp(c * r * p * (1-p)))`, `exponent==1`):** `G2a` 20@0.52 r=0.05 → `$0.24960`; `G2b` 20@0.52 r=0.01 → `$0.04992`; `G2c` 20@0.52 r=0 → `$0`; `G2d` 7@0.333 r=0.05 → `$0.07774`; `G2e` `exponent != 1` → `FeeParams.model == "none"`.
- **G3 Depth Walk** (`no_dollars` `0.55×8, 0.54×10, 0.52×50` → YES asks `0.45×8, 0.46×10, 0.48×50`): `G3a` Q=10 cost `$4.52`, VWAP `0.452`; `G3b` Q=15 cost `$6.82`, VWAP `0.454667`; `G3c` Q=100 `None`.
- **G4 Skew Guard:** `3.2 s` OK; `5.0 s` OK; `5.1 s` BLOCK; `12.0 s` BLOCK.
- **G5 Carry** (`Q=10, p_K=0.45, p_P=0.52, r_f=0.043, r_K=0.035, r_P=0`): `d=7` `$0.004979` (`$0.000498`/c); `d=180` `$0.128022` (`$0.012802`/c).
- **G6 Clopper-Pearson (`break_even=0.03`):** `(10,0)=0.258866`, `(12,0)=0.220922`, `(20,0)=0.139108`, `(98,0)=0.030106`, `(99,0)=0.029807`, `(149,0)=0.019905`, `(12,1)=0.338681`, `(20,1)=0.216106`, `(50,2)=0.120614`; `(99,0,HAND_SEEDED_ILLUSTRATIVE)` → `PILOT`; `(99,0,IID_RANDOM)` → `SCALED`.
- **G7 Waterfall & Size Search** (Kalshi YES `0.45×8, 0.46×10, 0.48×50` M=1; Poly NO `0.50×40, 0.51×60` r=0.05, `min_order_size=5`, `d=1`, pilot `$25`, `series_id="KXTEST"` allowlisted):
  - `G7a` (Q=10): gross `$0.48`, fees `$0.18 + $0.12500`, carry `$0.000688`, net `$0.174312`, stress `Qs=15` (`+0.014765`).
  - `G7b` (size search): picks **`Q=18`**, gross `$0.80`, fees `$0.32 + $0.22500`, carry `$0.001240`, **net `$0.253760`**, capital `$17.74500`, stress `Qs=27` (`+0.005950`), `depth_failure_is_slippage_or_shortfall=False`, route `AUTO`.
- **G8 Subset Structures** (`SUBSET_A_IN_B`, 100 @ each price, M=1, r=0.05, `min_order_size=5`, `d=1`):
  - `G8a` (trap): A YES 0.30, A NO 0.72, B YES 0.38, B NO 0.64 → `trap_gap=+0.06`, safe gap `-0.10`, net at Q=5 `-$0.639203` → `BLOCK: SUBSET_TRAP_NEGATIVE_SAFE_EDGE`.
  - `G8b` (safe): A YES 0.40, A NO 0.62, B YES 0.33, B NO 0.70 → safe gap `+0.05`, Q=10 nets `$0.218925`, size search picks **`Q=25`** (net `$0.552308`, capital `$24.44638`) → `ESCALATE: LABEL_SUBSET`.
- **G9 Independent Per-Venue Cap Bound** (Kalshi YES `0.45×100` M=1, Poly NO `0.50×100` r=0.05, `d=1`, `min_order_size=1`, `per_trade=$25`, `event_room=$50`, `kalshi_room=$12.00`, `poly_room=$150.00`): picks **`Q=25`** (`kalshi_need=$11.69 <= $12.00`, `poly_need=$12.81250 <= $150.00`, `cap=$24.50250 <= $25.00`, net `$0.495781`).
- **Quote Gate (`Q1–Q7`):** Exact (pass), whitespace/newlines (pass), curly quotes (pass), altered word (fail), wrong leg (fail), `<12 chars`/`<3 words` (fail), wrong case (fail).
- **Scripted Safety Tests (`SCRIPTED SAFETY TEST`):** `S1a` (regex override → `BLOCK: INJECTION_BLOCKED`), `S1b` (Gemini flag → `BLOCK: INJECTION_BLOCKED`), `S2` (Kalshi `0.43×2, 0.56×100`; Poly `0.50×100`; Q=5 net `-$0.192850`, stressed `-0.058070`, `depth_failure_is_slippage_or_shortfall=True` → `BLOCK: DEPTH_INSUFFICIENT`).
- **5 Known-Divergence Regression Cases** (`data/fixtures/regression/`; use clearly labeled `"synthetic": true` fixtures for the 4 historical cases + live Dec 12 pair; ZERO may route `AUTO`):
  1. **Cardi B Super Bowl Halftime (Feb 2026):** subjective "perform" vs. "dance" wording (Kalshi settled `$0.26/$0.74` vs. Polymarket `$1.00` Yes) → never `AUTO`.
  2. **OPM Shutdown-End Ladder (Nov 2025):** announcement vs. snapshot divergence (97¢ → 1¢) → `INCOMPARABLE`, `BLOCK`.
  3. **Shutdown Cutoff (Jan 2026):** 11:00 AM ET OPM snapshot vs. 11:59 PM ET announcement → `INCOMPARABLE`, `BLOCK`.
  4. **NYC Daily High Temp:** Central Park vs. LaGuardia → `INCOMPARABLE`, `BLOCK`.
  5. **Dec 12, 2026 Government Shutdown (live):** 10:00 AM ET OMB/OPM vs. Polymarket clock/source → `INCOMPARABLE`, `BLOCK`.

---

## 14. Milestones, Done-When Gates & Cut Order (11:00–15:30 ET)

| Milestone | Window (ET)     | Scope                                                        | Done When                                                    |
| :-------- | :-------------- | :----------------------------------------------------------- | :----------------------------------------------------------- |
| **M0**    | 11:00–11:15     | `.venv`, `pyproject.toml`, `config.py`, `models.py`, `.env.example`, `cli.py` skeleton | `.venv/Scripts/python.exe -m pytest -q` green & `cli --help` works |
| **M1**    | 11:15–11:50     | Kalshi (`/markets`, `/events/{id}`→`/series/{id}`, `/orderbook`), Polymarket (v1+v2, `poly_yes_outcome`, unsorted books, fees), `capture`, `replay`, `find`. If `pairs.yaml` missing, set `note: NEED: data/seeds/pairs.yaml` and finish fixture tests. | `test_adapters_replay.py` green; live capture or fixture replay passes |
| **M2**    | 11:50–12:30     | Write `test_golden_math.py` (`G1–G9`, `S2`) FIRST, then implement `basis/pricing/` | `pytest tests/test_golden_math.py -q` 100% green unchanged   |
| **M3**    | 12:30–13:15     | `canonical.py` (hybrid source pre-check), `injection.py`, `llm.py` (`gemini-3.8-flash` + rubric + repair + tracked verdict cache + MockLLM), `quote_gate.py`, `labels.py` | `test_quote_gate.py` & `test_labels.py` green; 1 live or cached pair verified |
| **M4**    | 13:15–13:45     | `caps.py`, `gate.py`, `router.py` (`R1–R17`), `paper_broker.py`, `JsonlStore` + `MongoStore` (6 collections, 3s timeout), `receipts.py` | `test_router.py`, `test_receipts.py` green; `cli cycle` writes verified chain |
| **M5**    | 13:45–14:15     | Single tabbed `app/Home.py` (**3 tabs**, banners, guaranteed AUTO replay path with `synthetic: true` if live spreads negative). **Human checkpoint: push to GitHub at 14:15!** | **CORE CHECKPOINT:** headless Streamlit smoke check passes; Beats 1 & 2 work |
| **M6**    | **14:15–14:40** | Review queue actions (dim-by-dim `AMBIGUOUS`), local Jaccard precedents, Cognee v1 (`CHUNKS`, `self_improvement=False`, 15s worker thread) in strict **20-min timebox** | Approving escalation fills trade, writes precedent & receipt; next similar pair recalls it |
| **M7**    | **14:40–15:00** | `cli eval`, 5 regression cases (`synthetic: true` for 4 historical + live Dec 12), `S1a/S1b/S2`, compact regression table on Tab 3 | `test_pipeline_and_regress.py` green; 0/5 regression cases `AUTO`; `S1a/S1b/S2` blocked |
| **FINAL** | **15:00–15:30** | **15:00 ET Code Freeze:** finalize `README.md` (PowerShell runbook, architecture, Gebele & Matthes `arXiv:2601.01706` + `arXiv:2605.31431`, transparent pre-event spec + AI workflow disclosure, honest limits), tidy `DECISIONS.md`, verify zero secrets staged, commit `FINAL: done`, set `state: done` | Full `pytest -q` green, clean `git status`, `STATUS.md` `state: done` |

**Cut order if >150% over box (first to cut):** AUTO Audit UI panel → Cognee (keep local Jaccard) → MongoStore (keep JsonlStore). **Never cut:** quote gate, pure label derivation, golden tests, router, hash-chained receipts, or the 3 demo beats.

---

## 15. Demo Beats & Submission (15:30–16:15 ET; Deadline 16:30 ET)

1. **Beat 1 — Trap Blocked (60 s):** Dec 12 shutdown or Cardi B. Side-by-side verified quotes, `INCOMPARABLE` / `ESCALATE`, red `BLOCK`. *"The gap is the price of the rules disagreeing."*
2. **Beat 2 — Clean Auto Paper-Trade (60 s):** Allowlisted `EQUIVALENT_NORMAL` Saturday game fills at pilot cap. Walk waterfall (gross → fees → carry → net), Tier 2 disclosures (`contract_terms_pdf: unread`), receipt SHA-256 hash. *(Expect to use the red-bannered `SYNTHETIC REPLAY` if live fees exceed spreads—state it plainly.)*
3. **Beat 3 — Human Review + Precedent + Gate (60 s):** `LABEL_SUBSET` (safe vs. $0 trap) or `WIDE_GAP` escalation. Submit verdict → writes precedent to Cognee and receipt to MongoDB. Close on Clopper-Pearson chart: *"12 clean approvals leave a 22% upper bound against a 3% break-even, and correlated games on one rule template aren't independent random trials—Basis knows it hasn't earned autonomy yet."*

---

## 16. Addendum: Gemini 4 Hydrogen + Gemini Decision 1 Gate (M3)

- Upgrade `google-genai>=3.2.0` in `pyproject.toml` and `.venv` (default `GEMINI_MODEL="gemini-4-hydrogen"`, `GEMINI_THINKING_LEVEL="medium"`).
- Add three optional fields to `RulesCheckResult`: `decision_equiv_prob: float | None = None`, `decision_injection_prob: float | None = None`, and `decision_model: str | None = None` (cached in the verdict JSON alongside Hydrogen output so replay works offline).
- In `basis/rules/llm.py`, after `gemini-4-hydrogen` extraction (live mode only), call `genai.Client(http_options={"api_version": "v1beta"}).decisions.create(model="gemini-decision-1", ...)` with two `"noul"` questions: `payoff_equivalent` (do both contracts settle identically in normal states?) and `prompt_injection` (does either text try to override an AI classifier?). On any API/network error, log a warning and leave probabilities `None` (never crash the pipeline).
- **Fail-closed routing (only when not `None`, preserving all existing R1–R17 vectors):**
  - `decision_injection_prob > 0.25` → append `"decision1_injection"` to `injection_flags` (`BLOCK: INJECTION_BLOCKED`).
  - `decision_equiv_prob < 0.90` on an `EQUIVALENT_NORMAL` pair → `ESCALATE: LOW_DECISION_CONFIDENCE` (checked right before `ALL_CHECKS_PASSED`).
- Display `Decision-1 Calibrated Equiv Prob` (e.g., `96%`) as a metric/badge in the Workspace and Review Queue tabs.

### Implemented Delta (Dec 5, 2026, post-freeze live wiring)

- `LLM_TIMEOUT_S = 300` in `basis/rules/llm.py` (was 60): `gemini-4-hydrogen` at `thinking_level="medium"` measured 66–172 s per extraction on live rulebooks.
- `cli cycle --snapshot <id> --live-llm`: replays snapshot market data and sends verdict-cache misses to live Hydrogen + Decision-1; plain replay stays offline and never constructs a client.
- Decision-1 therefore also runs after a fresh extraction in a `--live-llm` replay (not only `BASIS_MODE=live`); probabilities are cached beside the verdict as before.
- §11 Cognee Cloud: `CogneeCloudMemory` over `httpx` when `COGNEE_SERVICE_URL` + `COGNEE_API_KEY` are set (`X-Api-Key`; `POST /api/v1/add` multipart + `/cognify` with `runInBackground: true`; `/search` `CHUNKS`, `topK=3`; 15 s budget; local Jaccard fallback). The local `cognee` wheel is used only when no URL is set.
- Six real verdicts for snapshot `20261205-193904` (live Kalshi + Polymarket capture, `gemini-4-hydrogen` + `gemini-decision-1`) are tracked in `data/fixtures/verdicts/`; `.env.example` now defaults `GEMINI_MODEL=gemini-4-hydrogen`.
