# Basis

Evidence-gated, **paper-traded** cross-venue prediction market arbitrage agent comparing **Kalshi** (leg A) and **Polymarket** (leg B). Built for the Agentic Finance Hack (NYC, Dec 5, 2026).

A price gap between two venues is only an arbitrage if both contracts pay out on the same event. Basis treats the gap as a claim to be checked: an LLM proposes, per rule dimension, how the two rulebooks relate and must quote both texts verbatim; pure Python verifies every quote, derives the payoff label, prices the executable book after fees and carry, applies caps, and routes the pair to `AUTO`, `ESCALATE` or `BLOCK`. Every decision is written to a SHA-256 hash-chained receipt ledger.

**No real orders, accounts, wallets or keys.** Every venue call is a keyless read-only `GET`. There is no order-placement code and no trading SDK in the repo.

> **Read this first: nothing in this repo has run on real market data yet.** Every demo beat, all five regression cases and the three safety cases replay **synthetic** fixtures with **scripted** `mock-llm` verdicts. No live Gemini, Decision-1, MongoDB or Cognee call has ever been made by this code. See [Honest limits](#honest-limits).

Full specification: [`SPEC.md`](SPEC.md). Judgment calls made during the build: [`DECISIONS.md`](DECISIONS.md).

## Runbook (Windows PowerShell)

Requires Python 3.12 (3.11+ works). Run everything from the repo root.

### 1. Install

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. Verify offline (no keys, no network)

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m basis.cli regress
.venv\Scripts\python.exe -m basis.cli status
```

`pytest` runs 213 tests. `regress` replays the 5 known-divergence cases and 3 scripted attacks through the real pipeline and must print `regression cases routed AUTO: 0/5` and `suite: OK`.

### 3. Dashboard (synthetic demo, works offline)

```powershell
.venv\Scripts\python.exe -m streamlit run app/Home.py
```

Pick the `synthetic-demo (SYNTHETIC demo)` snapshot and press **Run Cycle**. It shows a red `SYNTHETIC` banner and produces one pair of each route:

| Pair | Route | What it shows |
| :-- | :-- | :-- |
| Invented game, same rules | `AUTO` | Paper fill, waterfall gross → fees → carry → net, receipt hash |
| "Harbor City shutdown" trap | `BLOCK: LABEL_INCOMPARABLE` | Side-by-side verified quotes where the rules disagree |
| Invented margin market | `ESCALATE: LABEL_SUBSET` | Goes to the Review Queue & Precedents tab; approving writes a paper trade, a precedent and a receipt |

Each demo cycle consumes the per-event cap, so a third `AUTO` shrinks or blocks by design. Use **Archive ledger & start fresh** in the sidebar to reset (it moves the JSONL files into `data\ledger\archive\`, it does not delete them). Stop the server with `Ctrl+C`.

### 4. Live data (optional; needs human-provided inputs)

```powershell
Copy-Item .env.example .env
notepad .env
```

Set in `.env`:

- `GEMINI_API_KEY`, and `GEMINI_MODEL=gemini-4-hydrogen` (`.env.example` still says `gemini-3.8-flash`; the code default is `gemini-4-hydrogen` per SPEC §16).
- `AUTO_SERIES_ALLOWLIST`: comma-separated Kalshi series tickers a human has verified at rule-template level. Empty means every `AUTO` candidate escalates.
- `BASIS_MODE=live` to fetch fresh books; leave `replay` to run from snapshots.
- Optional: `MONGODB_URI` (falls back to local JSONL after 3 s), `COGNEE_ENABLED=true` plus `pip install -e ".[cognee]"`.

Then create `data\seeds\pairs.yaml` (SPEC §5) with human prelabels and run:

```powershell
.venv\Scripts\python.exe -m basis.cli find "shutdown"      # discover candidate markets on both venues
.venv\Scripts\python.exe -m basis.cli capture              # freeze markets + books into data\snapshots\<id>\
.venv\Scripts\python.exe -m basis.cli cycle --snapshot <id>
.venv\Scripts\python.exe -m basis.cli eval                 # prelabels vs verifier labels
```

`capture` never overwrites a snapshot. `cycle --snapshot` always replays and never constructs a Gemini client. With no snapshot present, `cycle` exits 2 with "no snapshots".

### Kill switch

Set `KILL_SWITCH=true` in `.env`, or use the **Kill Switch** toggle in the sidebar. Every pair then routes `BLOCK`.

## Architecture

```
            ┌──────────────────────── run_cycle (basis/pipeline.py) ────────────────────────┐
 Kalshi ──┐ │ 1 Ingest      2 Check rules        3 Price       4 Risk      5 Route  6 Act    │
          ├─┼─▶ adapters/ ─▶ rules/ ───────────▶ pricing/ ───▶ risk/ ────▶ routing/ ─▶ execution/ + ledger/
 Poly ────┘ │  (or frozen    injection scan      VWAP depth    caps        fail-     paper fill /
            │   snapshot)    source pre-check    quad. fees    Clopper-    closed    review item /
            │                LLM evidence        carry         Pearson     table     hash-chained
            │                QUOTE GATE (pure)   1.5x stress   gate                  receipt
            │                LABEL (pure)        size search   kill switch
            └────────────────────────────────────────────────────────────────────────────────┘
```

| Stage | Package | What it does |
| :-- | :-- | :-- |
| Ingest | `basis/adapters/` | Kalshi + Polymarket metadata, canonical rules text (SHA-256), fee parameters, both order books. Live and replay share one parsing path over a swappable HTTP client. |
| Check rules | `basis/rules/` | Regex injection scan; deterministic settlement-source pre-check; LLM returns per-dimension relation + verbatim quotes; quote gate verifies each quote is in the rules text; label derived in pure Python (`EQUIVALENT_NORMAL`, `A_SUBSET_B`, `B_SUBSET_A`, `AMBIGUOUS`, `INCOMPARABLE`). Optional Decision-1 probability gate (SPEC §16), live only. |
| Price | `basis/pricing/` | Chooses leg structure, walks executable depth, quadratic fees, venue-weighted carry, 1.5× depth stress, quote-skew guard, size search. `Decimal` throughout. |
| Risk | `basis/risk/` | Per-trade, per-event and per-venue caps; exact Clopper-Pearson autonomy gate; kill switch rule. |
| Route | `basis/routing/` | Pure fail-closed decision table → `AUTO` / `ESCALATE` / `BLOCK` with ordered reason codes. |
| Act & record | `basis/execution/`, `basis/ledger/` | Paper broker re-runs the BLOCK checks before any fill. `JsonlStore` or `MongoStore`, six collections. Receipts chain by SHA-256; `verify_chain()` detects edits. |
| Review | `basis/review/` | Review queue, dimension-by-dimension resolution of `AMBIGUOUS`, precedent memory (local Jaccard always on; Cognee adapter optional). |
| UI | `app/Home.py`, `basis/dashboard.py` | Streamlit, three tabs: Workspace; Review Queue & Precedents; Ledger, Autonomy Gate & Eval. View logic has no Streamlit import so it is unit-tested. |

**Division of labor.** Humans verify payoff equivalence once per rule template (the allowlist). The LLM proposes quote-grounded relations per instance. Deterministic Python verifies quotes, derives the label, prices, caps and routes. The Clopper-Pearson gate bounds the residual reading error and stays closed until audits come from an IID random sample of `AUTO` decisions.

**Pure core.** `basis/pricing/`, `basis/risk/`, `basis/routing/`, `rules/quote_gate.py`, `rules/labels.py` and `rules/injection.py` do no I/O and make no LLM calls. A cached verdict stores only raw LLM output, so the quote gate and label derivation re-run on every load and cannot be bypassed.

### Tests

| File | Covers |
| :-- | :-- |
| `tests/test_golden_math.py` | Golden pricing vectors G1–G9 and S2 (expected values fixed by the spec) |
| `tests/test_quote_gate.py`, `tests/test_labels.py` | Quote verification and label derivation |
| `tests/test_router.py` | Router rows R1–R17 and the §16 row |
| `tests/test_receipts.py` | Hash chain and tamper detection |
| `tests/test_adapters_replay.py` | Venue parsing, snapshot capture and replay |
| `tests/test_pipeline_and_regress.py` | End-to-end cycle, 5 regression cases, S1a/S1b/S2 |
| `tests/test_review.py`, `tests/test_dashboard.py` | Review flow and headless Streamlit `AppTest` smoke |

## Honest limits

**What has not been exercised**

- **No real market snapshot exists.** `data/seeds/pairs.yaml` was never provided, so `capture` has never produced a snapshot. The adapters were smoke-checked once against the live public endpoints (read-only), and are otherwise tested on hand-written fixtures.
- **No LLM has read a real rulebook.** No `GEMINI_API_KEY` was set. The `gemini-4-hydrogen` and `gemini-decision-1` code paths were written against the installed SDK types (`google-genai` 3.7.0) and have never been called. Every verdict in the repo is scripted, stored as `model: "mock-llm"` with `"synthetic": true`.
- **All five regression cases are synthetic, including the "live" Dec 12, 2026 shutdown pair.** Their rulebooks are paraphrases written from the public story of each divergence, not venue rule text; the books are invented. The suite proves that the pipeline routes those texts and scripted verdicts correctly. It does **not** prove that Gemini reads the real rulebooks correctly.
- **`cli eval` agreement is circular** until a real snapshot with human prelabels exists: with none, it falls back to the synthetic fixtures (9/9) and says so.
- **MongoDB never ran.** `MongoStore` is implemented; only its fallback to JSONL is tested. All receipts so far are local JSONL.
- **Cognee never ran.** The adapter follows the SPEC §11 call shape and is tested against a fake module; the package is not installed. Every precedent recall is local Jaccard word overlap, which is a keyword match, not semantic memory.
- **Decision-1 badge shows `n/a`** in replay and in the demo, because that gate runs live only and no probability is ever invented.

**Design limits that remain true with real data**

- **The autonomy gate has not been earned.** No IID random audit sample of `AUTO` decisions exists, so the gate is closed and any readout is illustrative. Twelve clean approvals would still leave roughly a 22% upper bound on the error rate against a ~3% break-even, and correlated games on one rule template are not independent trials.
- **The quote gate checks that a quote exists in the text, not that the model's reading of it is right.** A verbatim quote can still support a wrong relation. That residual is what the allowlist, human review and the gate are for.
- **Tier 2 tail risks are disclosed, not resolved.** Linked contract-terms PDFs are not read (`contract_terms_pdf: unread`).
- **Paper fills are optimistic.** They assume both legs fill instantly at the snapshot's book, with no latency, queue position, partial fill or leg risk. Human-approved fills reuse the decision-time prices and do not re-fetch books or re-check caps, so in live mode they can use quotes older than the 30 s limit.
- **Fees and carry are modeled, not reconciled** against venue statements. Gas, withdrawal and bridging costs, capital lock-up beyond the carry term, and settlement disputes are outside the model.
- **Expect negative net edge on most real pairs** once fees are applied. The `AUTO` beat uses the red-bannered synthetic replay for that reason.
- **An `AMBIGUOUS` pair resolved to a subset label in review cannot be approved in place**; the cycle must be re-run to re-price it.
- **No forecasting, no alpha claim.** Basis makes no directional prediction and no claim of profitability.

## Pre-event spec & AI workflow disclosure

- **Spec written before the event.** [`SPEC.md`](SPEC.md) was prepared by the human team ahead of the build window and committed to this repo unchanged. It fixes the architecture, domain models, router table, thresholds and the golden test vectors with their expected values. §16 (Gemini 4 Hydrogen + Decision-1) was added by the human during the build. No application code existed before the event; `git log` starts at M0.
- **Code written by an AI agent.** All code, tests, fixtures and this README were written during the event by Claude Code (Anthropic) running headless on native Windows. An external supervisor script (`loop.py`, kept outside this repo) started one fresh session per milestone, M0 through FINAL; [`CLAUDE.md`](CLAUDE.md) is the protocol those sessions followed. Each session resumed from `STATUS.md`, `PROGRESS.md`, `DECISIONS.md` and git, not from memory.
- **Human role during the build.** Authoring the spec and the §16 addendum, and supervising. The human-owned inputs the agent asked for (`pairs.yaml`, allowlist, API keys) had not been supplied when the build finished, which is why everything shown is synthetic.
- **Guardrails on the agent.** It was forbidden to edit golden expected values or human prelabels, to fabricate live data, to read `.env`, to place orders, or to push. Unsettled judgment calls are logged one per line in [`DECISIONS.md`](DECISIONS.md) with how to undo each.
- **Models in the product.** Google Gemini (`gemini-4-hydrogen`) for evidence extraction and `gemini-decision-1` for the calibrated-probability gate are wired in but, as stated above, never called.

## References

Named in `SPEC.md` §14 as the background for this project. The build agent did not fetch or verify these papers; consult them directly.

- Gebele & Matthes, arXiv:2601.01706.
- arXiv:2605.31431.

## Repo layout

```
app/Home.py            Streamlit dashboard (3 tabs)
basis/                 pipeline, adapters, rules, pricing, risk, routing, execution, ledger, review
data/fixtures/         tracked SYNTHETIC demo + regression snapshots and scripted verdicts
data/seeds/            human-owned pairs.yaml (not yet provided)
data/snapshots/        human-owned captured snapshots (none yet)
data/ledger/           local JSONL receipts (git-ignored)
tests/                 213 tests, all offline
SPEC.md  CLAUDE.md  DECISIONS.md  PROGRESS.md  STATUS.md
```
