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
