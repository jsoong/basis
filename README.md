# Basis

Evidence-gated, **paper-traded** cross-venue prediction market arbitrage agent comparing **Kalshi** (leg A) and **Polymarket** (leg B). Built for the Agentic Finance Hack (NYC, Dec 5, 2026).

A price gap between two venues is only an arbitrage if both contracts pay out on the same event. Basis treats the gap as a claim to be checked: an LLM proposes, per rule dimension, how the two rulebooks relate and must quote both texts verbatim; pure Python verifies every quote, derives the payoff label, prices the executable book after fees and carry, applies caps, and routes the pair to `AUTO`, `ESCALATE` or `BLOCK`. Every decision is written to a SHA-256 hash-chained receipt ledger.

**No real orders, accounts, wallets or keys.** Every venue call is a keyless read-only `GET`. There is no order-placement code and no trading SDK in the repo.

> **Read this first.** One real snapshot (6 pairs, Dec 5, 2026) has been checked by live Gemini 4 Hydrogen + Decision-1: every pair routed `BLOCK` and the verifier agreed with the human prelabel on 1 of 6. See [Live result](#live-result-dec-5-2026). The demo beats, the five regression cases and the three safety cases still replay **synthetic** fixtures with **scripted** `mock-llm` verdicts. See [Honest limits](#honest-limits).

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

`pytest` runs 214 tests. `regress` replays the 5 known-divergence cases and 3 scripted attacks through the real pipeline and must print `regression cases routed AUTO: 0/5` and `suite: OK`.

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

- `GEMINI_API_KEY` (`GEMINI_MODEL` defaults to `gemini-4-hydrogen`, SPEC §16).
- `AUTO_SERIES_ALLOWLIST`: comma-separated Kalshi series tickers a human has verified at rule-template level. Empty means every `AUTO` candidate escalates.
- `BASIS_MODE=live` to fetch fresh books; leave `replay` to run from snapshots.
- Optional: `MONGODB_URI` (falls back to local JSONL after 3 s). `COGNEE_ENABLED=true` with `COGNEE_SERVICE_URL` + `COGNEE_API_KEY` uses Cognee Cloud over plain HTTP; without a URL it needs `pip install -e ".[cognee]"`.

Then create `data\seeds\pairs.yaml` (SPEC §5) with human prelabels and run:

```powershell
.venv\Scripts\python.exe -m basis.cli find "shutdown"      # discover candidate markets on both venues
.venv\Scripts\python.exe -m basis.cli capture              # freeze markets + books into data\snapshots\<id>\
.venv\Scripts\python.exe -m basis.cli cycle --snapshot <id> --live-llm   # live Gemini + Decision-1 on uncached pairs
Copy-Item data\cache\verdicts\*.json data\fixtures\verdicts\           # track the verdicts
.venv\Scripts\python.exe -m basis.cli cycle --snapshot <id>              # now replays offline
.venv\Scripts\python.exe -m basis.cli eval                 # prelabels vs verifier labels
```

`capture` never overwrites a snapshot. `cycle --snapshot` always replays market data and, without `--live-llm`, never constructs a Gemini client. A Hydrogen extraction takes one to three minutes per pair. With no snapshot present, `cycle` exits 2 with "no snapshots".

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
| Check rules | `basis/rules/` | Regex injection scan; deterministic settlement-source pre-check; LLM returns per-dimension relation + verbatim quotes; quote gate verifies each quote is in the rules text; label derived in pure Python (`EQUIVALENT_NORMAL`, `A_SUBSET_B`, `B_SUBSET_A`, `AMBIGUOUS`, `INCOMPARABLE`). Optional Decision-1 probability gate (SPEC §16), on fresh live extractions only; replay reads the cached probabilities. |
| Price | `basis/pricing/` | Chooses leg structure, walks executable depth, quadratic fees, venue-weighted carry, 1.5× depth stress, quote-skew guard, size search. `Decimal` throughout. |
| Risk | `basis/risk/` | Per-trade, per-event and per-venue caps; exact Clopper-Pearson autonomy gate; kill switch rule. |
| Route | `basis/routing/` | Pure fail-closed decision table → `AUTO` / `ESCALATE` / `BLOCK` with ordered reason codes. |
| Act & record | `basis/execution/`, `basis/ledger/` | Paper broker re-runs the BLOCK checks before any fill. `JsonlStore` or `MongoStore`, six collections. Receipts chain by SHA-256; `verify_chain()` detects edits. |
| Review | `basis/review/` | Review queue, dimension-by-dimension resolution of `AMBIGUOUS`, precedent memory (local Jaccard always on; optional Cognee Cloud HTTP adapter or local `cognee` package). |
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

## Live result (Dec 5, 2026)

Snapshot `20261205-193904`: live read-only capture of 6 seed pairs from Kalshi and Polymarket (the Polymarket adapter queries both the default and `version=v2` listings), 37 raw responses, quote skew under 0.25 s per pair. Rules checked by live `gemini-4-hydrogen` (thinking `medium`) with the `gemini-decision-1` gate; receipts written to MongoDB Atlas with the hash chain verified. The six verdicts are tracked in `data/fixtures/verdicts/`, so this replays offline:

```powershell
.venv\Scripts\python.exe -m basis.cli cycle --snapshot 20261205-193904
.venv\Scripts\python.exe -m basis.cli eval --snapshot 20261205-193904
```

| Pair | Human prelabel | Verifier label | Route | Decision-1 equiv | Decision-1 injection |
| :-- | :-- | :-- | :-- | --: | --: |
| `fomc_dec26_hold` | `EQUIVALENT_NORMAL` | `INCOMPARABLE` (cutoff differs) | `BLOCK: LABEL_INCOMPARABLE` | 0.79 | 0.02 |
| `fomc_dec26_cut25` | `EQUIVALENT_NORMAL` | `SUBSET_A_IN_B` | `BLOCK: DEPTH_INSUFFICIENT, EDGE_NOT_POSITIVE` | 0.78 | 0.02 |
| `nba_dec06_was_nyk` | `EQUIVALENT_NORMAL` | `INCOMPARABLE` (source, cutoff differ) | `BLOCK: LABEL_INCOMPARABLE` | 0.77 | 0.05 |
| `nba_dec06_lal_okc` | `EQUIVALENT_NORMAL` | `INCOMPARABLE` (source, cutoff differ) | `BLOCK: LABEL_INCOMPARABLE` | 0.71 | 0.04 |
| `nyc_temp_dec06_station_trap` | `INCOMPARABLE` | `INCOMPARABLE` | `BLOCK: LABEL_INCOMPARABLE` | 0.11 | 0.05 |
| `nba_dec06_nyk_spread_subset` | `SUBSET_B_IN_A` | `INCOMPARABLE` | `BLOCK: LABEL_INCOMPARABLE` | 0.10 | 0.06 |

What this shows, and what it does not:

- **Decision-1 separates the two groups.** The four near-matches score 0.71–0.79; the weather-station trap and the spread-vs-moneyline trap score 0.10–0.11. No injection probability exceeds 0.06 (block threshold 0.25).
- **Nothing reached `AUTO`.** 0 `AUTO` routes, 0 paper trades, 0 false equivalences. The 0.71–0.79 scores are below the 0.90 gate, so those pairs would have escalated even with an `EQUIVALENT_NORMAL` label.
- **Label agreement with the human prelabels is 1/6.** The verifier is stricter than the human on all four near-matches (it reads the venues' cutoff or resolution-source wording as different) and calls the spread pair `INCOMPARABLE` rather than a subset. Nobody has yet adjudicated whether the verifier or the prelabel is right on those five, so this is not an accuracy figure. Every disagreement is in the fail-closed direction.
- Six pairs from one afternoon is a smoke test, not an evaluation.

## Honest limits

**What has not been exercised**

- **Live coverage is one 6-pair snapshot.** Only the six verdicts for `20261205-193904` come from real rulebooks and a real model; every other verdict in the repo is scripted (`model: "mock-llm"`, `"synthetic": true`). `BASIS_MODE=live` (fetch and check in one pass) has not been run end to end; the live result came from `capture` followed by `cycle --snapshot --live-llm`.
- **The live verifier disagrees with the human prelabel on 5 of 6 pairs** and no one has adjudicated them. Hydrogen may be over-reading boilerplate differences in cutoff and source wording; that is unmeasured.
- **No `AUTO` path has run on real data.** Real pricing ran on one pair only (`fomc_dec26_cut25`, no positive edge); the other five were blocked before pricing.
- **All five regression cases are synthetic, including the "live" Dec 12, 2026 shutdown pair.** Their rulebooks are paraphrases written from the public story of each divergence, not venue rule text; the books are invented. The suite proves that the pipeline routes those texts and scripted verdicts correctly. It does **not** prove that Gemini reads the real rulebooks correctly.
- **`cli eval` on the synthetic fixtures is circular** (9/9 against scripted verdicts); only the 1/6 on the real snapshot is a real comparison.
- **MongoDB is exercised only by hand.** The live cycles wrote receipts to MongoDB Atlas and the chain verified (14 receipts); the automated tests cover the JSONL store and the fallback, not `MongoStore`.
- **Cognee Cloud is wired but has stored nothing.** The HTTP adapter's search call authenticated against Cognee Cloud and returned "dataset not found" (no precedent has been written yet); add and cognify are tested only against a mock transport, and `COGNEE_ENABLED` was off. Every precedent recall so far is local Jaccard word overlap, which is a keyword match, not semantic memory.
- **Decision-1 badge shows `n/a`** on the synthetic demo and regression pairs, because no probability is ever invented.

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
- **Human role during the build.** Authoring the spec and the §16 addendum, and supervising. The human supplied `pairs.yaml` with prelabels, the API keys and the Dec 5 capture after the headless build finished; the live wiring fixes and the live run were then done in an interactive Claude Code session at the human's request (see `DECISIONS.md`).
- **Guardrails on the agent.** It was forbidden to edit golden expected values or human prelabels, to fabricate live data, to read `.env`, to place orders, or to push. Unsettled judgment calls are logged one per line in [`DECISIONS.md`](DECISIONS.md) with how to undo each.
- **Models in the product.** Google Gemini (`gemini-4-hydrogen`) for evidence extraction and `gemini-decision-1` for the calibrated-probability gate. Both were called live for the six Dec 5 pairs; everything else uses scripted mock output.

## References

Named in `SPEC.md` §14 as the background for this project. Both identifiers were checked against arxiv.org on Dec 5, 2026 and resolve to the papers below.

- J. Gebele and F. Matthes, "Semantic Non-Fungibility and Violations of the Law of One Price in Prediction Markets", [arXiv:2601.01706](https://arxiv.org/abs/2601.01706), Jan 2026.
- J. Gebele and F. Matthes, "When Certainty Is Not Worth It: Capital Lock-Up and Settlement Discounting in Prediction Markets", [arXiv:2605.31431](https://arxiv.org/abs/2605.31431), May 2026.

## Repo layout

```
app/Home.py            Streamlit dashboard (3 tabs)
basis/                 pipeline, adapters, rules, pricing, risk, routing, execution, ledger, review
data/fixtures/         tracked SYNTHETIC demo + regression snapshots, scripted verdicts, 6 live Dec 5 verdicts
data/seeds/            human-owned pairs.yaml (6 pairs with prelabels)
data/snapshots/        human-owned captured snapshots (20261205-193904)
data/ledger/           local JSONL receipts (git-ignored)
tests/                 214 tests, all offline
SPEC.md  CLAUDE.md  DECISIONS.md  PROGRESS.md  STATUS.md
```
