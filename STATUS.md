state: running
milestone: M5
task: M5.1 app/Home.py single master-detail dashboard
tests: 191 passed, 0 failed
last_commit: M4: done
updated: 2026-12-05T13:44-05:00
note: NEED: data/seeds/pairs.yaml (prelabels) + AUTO_SERIES_ALLOWLIST + GEMINI_API_KEY in .env (set GEMINI_MODEL=gemini-4-hydrogen there; .env.example still says 3.8-flash), then `python -m basis.cli capture`. Until then `cli cycle` has no snapshot to run (exit 2); M4 verified on a synthetic test snapshot only. No live Gemini/Decision-1/MongoDB call has run.
