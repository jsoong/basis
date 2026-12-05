state: running
milestone: M6
task: M6.1 review/queue.py review actions
tests: 197 passed, 0 failed
last_commit: M5: done
updated: 2026-12-05T13:50-05:00
note: NEED: data/seeds/pairs.yaml (prelabels) + AUTO_SERIES_ALLOWLIST + GEMINI_API_KEY in .env (set GEMINI_MODEL=gemini-4-hydrogen there; .env.example still says 3.8-flash), then `python -m basis.cli capture`. Dashboard works now on the built-in SYNTHETIC demo snapshot only (red banner; Beats 1 & 2 verified headless). No live Gemini/Decision-1/MongoDB call has run. Human checkpoint: push to GitHub at 14:15.
