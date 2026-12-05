state: running
milestone: FINAL
task: FINAL.1 finalize README.md
tests: 213 passed, 0 failed
last_commit: 0298c98 M7: cli eval + regress, regression cases, safety tests, Tab 3 table
updated: 2026-12-05T14:02-05:00
note: NEED: data/seeds/pairs.yaml (prelabels) + AUTO_SERIES_ALLOWLIST + GEMINI_API_KEY in .env (set GEMINI_MODEL=gemini-4-hydrogen there; .env.example still says 3.8-flash), then `python -m basis.cli capture`. Everything shown is SYNTHETIC: demo beats, all 5 regression cases (incl. the "live" Dec 12 pair: paraphrased, scripted verdicts) and S1a/S1b/S2. `cli regress`: 0/5 AUTO, 8/8 held. `cli eval` agreement is circular until a real snapshot exists. Cognee not installed; no live Gemini/Decision-1/MongoDB call has run.
