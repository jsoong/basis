state: running
milestone: M7
task: M7.1 cli eval + 5 regression cases
tests: 207 passed, 0 failed
last_commit: M6: done
updated: 2026-12-05T13:55-05:00
note: NEED: data/seeds/pairs.yaml (prelabels) + AUTO_SERIES_ALLOWLIST + GEMINI_API_KEY in .env (set GEMINI_MODEL=gemini-4-hydrogen there; .env.example still says 3.8-flash), then `python -m basis.cli capture`. All 3 beats work on the built-in SYNTHETIC demo snapshot only (red banner). Cognee adapter is written but cognee is NOT installed and never ran (local Jaccard recall only). No live Gemini/Decision-1/MongoDB call has run.
