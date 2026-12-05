# Basis — Progress (mirrors SPEC §14)

## M0
- [x] `.venv` (Python 3.12) + dependencies installed
- [x] `pyproject.toml`
- [x] `basis/config.py` (settings + threshold constants)
- [x] `basis/models.py` (domain models, SPEC §3)
- [x] `.env.example`
- [x] `basis/cli.py` skeleton (`capture|cycle|eval|regress|find|status`)
- [x] Gate: `.venv/Scripts/python.exe -m pytest -q` green & `cli --help` works

## M1
- [x] `adapters/base.py` Protocols + shared HTTP client (10 s timeout, 2 retries on 429/5xx)
- [x] `adapters/kalshi.py` (`/markets/{ticker}`, `/events/{id}` → `/series/{id}`, `/orderbook`, bid-to-ask inversion, fees)
- [x] `adapters/polymarket.py` (v1 + v2 token dispatch, `poly_yes_outcome`, unsorted books, fees)
- [x] `adapters/snapshot.py` + `cli capture` (never overwrite snapshots)
- [x] `adapters/replay.py`
- [x] `cli find`
- [x] If `data/seeds/pairs.yaml` missing: `note: NEED: data/seeds/pairs.yaml`, finish fixture tests
- [x] Gate: `tests/test_adapters_replay.py` green; live capture or fixture replay passes

## M2
- [x] Write `tests/test_golden_math.py` (`G1–G9`, `S2`) FIRST
- [x] `pricing/money.py`
- [x] `pricing/fees.py`
- [x] `pricing/depth.py`
- [x] `pricing/carry.py`
- [x] `pricing/skew.py`
- [x] `pricing/pricer.py` (leg structure, size search, per-venue caps, slippage flag)
- [x] Gate: `pytest tests/test_golden_math.py -q` 100% green, expected values unchanged

## M3
- [x] `rules/canonical.py` (canonical text, SHA-256, hybrid settlement-source pre-check)
- [x] `rules/injection.py`
- [x] `rules/prompt.py` + `rules/llm.py` (`gemini-3.8-flash`, rubric, 1x repair, tracked verdict cache, MockLLM)
- [x] `rules/quote_gate.py`
- [x] `rules/labels.py`
- [x] `rules/checker.py`
- [x] §16 addendum: `google-genai>=3.2.0`, default `gemini-4-hydrogen`, `decision_*` fields, Decision-1 gate in `rules/llm.py` (live only, cached, errors -> `None`), `decision1_injection` flag
- [x] Gate: `test_quote_gate.py` & `test_labels.py` green; 1 live or cached pair verified

## M4
- [x] `risk/caps.py`
- [x] `risk/gate.py` (Clopper-Pearson)
- [x] `routing/reasons.py` + `routing/router.py` (`R1–R17`)
- [x] §16: `ESCALATE: LOW_DECISION_CONFIDENCE` when `rules.decision_equiv_prob` is not `None` and `< config.DECISION_EQUIV_MIN` on `EQUIVALENT_NORMAL` (checked right before `ALL_CHECKS_PASSED`)
- [x] `execution/paper_broker.py`
- [x] `ledger/store.py` (`JsonlStore` + `MongoStore`, 6 collections, 3 s timeout)
- [x] `ledger/receipts.py` (hash chain + `verify_chain()`)
- [x] `pipeline.py` + `cli cycle`
- [x] Gate: `test_router.py`, `test_receipts.py` green; `cli cycle` writes verified chain

## M5
- [x] `app/Home.py` single master-detail dashboard, 3 tabs, banners
- [x] §16: `Decision-1 Calibrated Equiv Prob` badge in Workspace + Review Queue tabs
- [x] Guaranteed AUTO replay path (`synthetic: true` if live spreads negative)
- [x] Gate (CORE CHECKPOINT): headless Streamlit smoke check passes; Beats 1 & 2 work

## M6
- [x] `review/queue.py` (review actions, dim-by-dim `AMBIGUOUS` resolution)
- [x] `review/precedents.py` local Jaccard (always on)
- [x] Cognee v1 adapter (`CHUNKS`, `self_improvement=False`, 15 s worker thread) — strict 20-min timebox
- [x] Gate: approving escalation fills trade, writes precedent & receipt; next similar pair recalls it

## M7
- [ ] `cli eval`
- [ ] 5 regression cases (`synthetic: true` for 4 historical + live Dec 12)
- [ ] `S1a/S1b/S2` scripted safety tests
- [ ] Compact regression table on Tab 3
- [ ] Gate: `test_pipeline_and_regress.py` green; 0/5 regression cases `AUTO`; `S1a/S1b/S2` blocked

## FINAL
- [ ] Finalize `README.md` (PowerShell runbook, architecture, citations, AI workflow disclosure, honest limits)
- [ ] Tidy `DECISIONS.md`
- [ ] Verify zero secrets staged
- [ ] Gate: full `pytest -q` green, clean `git status`, `STATUS.md` `state: done`, commit `FINAL: done`
