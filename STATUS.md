state: done
milestone: FINAL
task: FINAL complete
tests: 213 passed, 0 failed
last_commit: 7560ea9 FINAL: README runbook + architecture + disclosure + honest limits, tidy DECISIONS
updated: 2026-12-05T14:06-05:00
note: NEED: data/seeds/pairs.yaml (prelabels) + AUTO_SERIES_ALLOWLIST + GEMINI_API_KEY in .env (set GEMINI_MODEL=gemini-4-hydrogen there; .env.example still says 3.8-flash), then `python -m basis.cli capture`. Build is done but everything shown is SYNTHETIC: demo beats, all 5 regression cases (incl. the "live" Dec 12 pair: paraphrased, scripted verdicts) and S1a/S1b/S2. `cli regress`: 0/5 AUTO, 8/8 held. No live Gemini/Decision-1/MongoDB/Cognee call has ever run. README References cite the two arXiv ids unverified; review the AI-workflow disclosure before submitting. Not pushed (agent never pushes). `Text Document.txt` left untracked.
