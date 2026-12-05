# Basis — Unattended Build Protocol

You are building Basis from `SPEC.md`. An external supervisor (`loop.py`) may run you headless, one fresh session per milestone. `SPEC.md` decides what to build; this file decides how to work. Where they disagree on process, this file wins.

## Environment (Native Windows + Git Bash)
- Your Bash tool runs **Git Bash on native Windows**. Virtualenv activation does **not** persist across separate Bash tool calls.
- Always invoke Python directly via `.venv/Scripts/python.exe` (e.g., `.venv/Scripts/python.exe -m pytest -q`, `.venv/Scripts/python.exe -m pip install ...`).
- In M0, create the venv with `py -3.12 -m venv .venv` (or `python -m venv .venv`).
- Always use `pathlib.Path` and `encoding="utf-8"` on every file open.
- Check Eastern Time with `TZ=America/New_York date +"%H:%M ET"`.

## Teammate Override
If a teammate is collaborating on `app/` or sponsor integrations on another branch, do **not** edit `app/` and do **not** auto-stash shared paths; check `DECISIONS.md` for current ownership boundaries.

## The Run Can Stop at Any Moment
A usage limit, crash, stall, or freeze can end your session mid-step. The next session starts fresh from disk and git—not from your memory:
- Work in small steps. After each step: run `.venv/Scripts/python.exe -m pytest -q`, tick `PROGRESS.md`, overwrite `STATUS.md`, and commit as `<M>: <short step>`.
- Never leave more than ~15 minutes of work uncommitted.
- Keep output concise (`pytest -q`, `git log --oneline -10`, no `-v`) to conserve 5-hour quota.

## Files You Maintain

**`STATUS.md`** — Overwrite at every checkpoint. `loop.py` reads the leading `key: value` block, so put NOTHING above it:
```text
state: running
milestone: M2
task: M2.3 fee + carry modules
tests: 24 passed, 0 failed
last_commit: a1b2c3d M2: golden tests + fees
updated: 2026-12-05T12:15-05:00
note: one line summary
```
- `state` is `running`, `blocked`, or `done`.
- Start `note:` with `NEED:` when the human must provide something while you continue other work (e.g., `NEED: data/seeds/pairs.yaml with prelabels and AUTO_SERIES_ALLOWLIST`). `loop.py` pushes that line to the human's phone immediately.

**`PROGRESS.md`** — Create in M0 with `## M0` through `## M7` and `## FINAL`, each with `- [ ]` items matching `SPEC.md §14`. Tick items as they pass.

**`DECISIONS.md`** — Log any judgment call not settled by `SPEC.md` as one line: `HH:MM ET | decision | why | how to undo`.

## Starting or Resuming a Session
1. Read `STATUS.md`, `PROGRESS.md`, and `DECISIONS.md`, then run `git status --short` and `git log --oneline -10`.
2. If the working tree is dirty:
   - **Explicit human-owned allowlist ONLY:** `data/seeds/pairs.yaml`, `data/snapshots/**`, `SPEC.md`, `.env.example`. If any of these are modified/untracked, commit ONLY those specific files unchanged as `<M>: add human file <path>` and never edit, stash, or delete them.
   - **Never stage or commit** `.env`, `*.key`, `*.pem`, `logs/`, or unknown root scratch files.
   - For your own uncommitted work under `basis/`, `tests/`, `app/`, `data/fixtures/`: run `.venv/Scripts/python.exe -m pytest -q`. If green, commit as `<M>: recover uncommitted work`. If red, run scoped stash `git stash push -m recovered-$(date +%H%M%S) -- basis tests app` (never `git stash -u` blindly) and redo the step cleanly.
3. Re-read the `SPEC.md` sections for your assigned milestone and resume from the first unticked item in `PROGRESS.md`.

## Finishing a Milestone
When the milestone's *Done when* gate in `SPEC.md §14` passes:
1. Run the verification command and confirm green output.
2. Tick completed items in `PROGRESS.md`.
3. Update `STATUS.md`: advance `milestone:` (`M0→M1→M2→M3→M4→M5→M6→M7→FINAL`), or after `FINAL` set `state: done`.
4. Commit `<M>: done` and **immediately end your turn** so `loop.py` starts the next milestone in a fresh context window.

## Never
- Ask questions. Choose the spec's preferred option, log in `DECISIONS.md`, and continue.
- Place real orders, load venue keys, or call authenticated/trading endpoints.
- Read, print, or commit `.env` (use `.env.example` for variable names).
- Fabricate live market data or edit a human `prelabel` in `pairs.yaml` or any expected value in `test_golden_math.py`.
- Run `git push`, `git reset --hard`, `git clean`, or `rm -rf`.
- Leave Streamlit or any background server running. Smoke-test Streamlit with a short timeout and terminate it before finishing.

## Freeze & Cut Order
- If a milestone runs 50% past its time box, apply the §14 cut order and log in `DECISIONS.md`.
- `loop.py` enforces the **15:00 ET code freeze** automatically and transitions to `FINAL` (hard stop **15:30 ET**). If you check the clock and see `>= 15:00 ET` during a non-FINAL milestone, commit/stash cleanly, set `milestone: FINAL` in `STATUS.md`, and end your turn.