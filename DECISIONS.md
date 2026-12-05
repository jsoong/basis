# Decisions

Format: `HH:MM ET | decision | why | how to undo`

13:15 ET | Ran `git init` (branch `main`) in M0 | Directory was not a git repo and CLAUDE.md requires a commit per step | Delete `.git/` (loses history)
13:15 ET | Read the clock with plain `date` (machine is on EST), not `TZ=America/New_York date` | Git Bash has no zoneinfo, so the `TZ=` form silently prints UTC (showed 18:13 when it was 13:13 ET) and would trip the 15:00 freeze check falsely | Revert to the `TZ=` form if the host timezone ever stops being Eastern
13:15 ET | `cognee` is an optional extra (`pip install -e .[cognee]`), not a core dependency | Heavy install; SPEC confines it to the M6 20-min timebox with local Jaccard always on | Move it into `[project].dependencies` in `pyproject.toml`
13:15 ET | Left root file `Text Document.txt` (empty, pre-existing) untracked and untouched | CLAUDE.md: never commit unknown root scratch files | `git add` it or delete it by hand
13:15 ET | `AUTO_SERIES_ALLOWLIST` held as a raw string in `Settings`, parsed by `auto_series_allowlist_set` (upper-cased) | pydantic-settings JSON-decodes list fields, which breaks on comma-separated values | Change the field to `list[str]` with a custom validator
13:15 ET | Added `tests/test_scaffold.py` (not in the SPEC §2 layout) | M0 gate needs a green pytest run before any spec'd test file exists | Delete the file
13:15 ET | M0 started ~13:13 ET, about 2 h behind the SPEC §14 windows | Supervisor start time | None; apply the §14 cut order as later milestones overrun
13:21 ET | Added `.gitattributes` with `data/** -text` | `core.autocrlf` would rewrite line endings in snapshots/fixtures and change their SHA-256 on another clone | Delete `.gitattributes`
13:27 ET | Skew is computed from `fetched_at` on both venues, not Polymarket's book `timestamp` (`venue_ts` is still parsed and stored) | Verified live: that `timestamp` is the book's last-change time (a day old on a quiet book) and Kalshi publishes none, so mixing them would BLOCK quiet-but-fresh books as SKEW_TOO_LARGE | Change `latest_ts()` in `basis/adapters/base.py` back to `q.venue_ts or q.fetched_at`
13:27 ET | Created `basis/rules/canonical.py` in M1 (block builder, `rules_sha256`, `normalize`); M3 only adds the settlement-source pre-check | `VenueMarket.rules_text`/`rules_sha256` are required when adapters build a market | None needed
13:27 ET | Snapshot = `manifest.json` + one `raw/NNN_*.json` per HTTP response; replay runs the same adapters over a `ReplayClient` | One parsing path for live and replay; hand edits stay visible per file | Rewrite `adapters/snapshot.py` + `replay.py`
13:27 ET | A manifest lacking an explicit `"synthetic": false` loads as synthetic; captures made through a non-live client are written `synthetic: true` | Hard rule 5: unlabeled data must never be shown as real | Relax the check in `replay.load_snapshot`
13:27 ET | Polymarket books use `GET /book?token_id=` per token (not batch `POST /books`); shared client is GET-only | SPEC allows either; keeps every venue call a plain keyless GET | Add `post()` to the client and batch in `PolymarketAdapter.get_quotes`
13:27 ET | Adapters signal gaps by raising `DataMissing` (`code = "DATA_MISSING"`) instead of returning partial markets | Fail closed; the M4 pipeline maps it to router row 2 | Catch and return placeholders instead
13:27 ET | `pairs.yaml` absent, so no live snapshot was captured in M1; gate met by fixture replay (hand-written fixtures in the test file) plus a live read-only smoke check of both adapters and `cli find` | SPEC §14 M1 fallback | Run `python -m basis.cli capture` once the seeds file exists
