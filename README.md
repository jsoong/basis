# Basis

Evidence-gated, **paper-traded** cross-venue prediction market arbitrage agent comparing Kalshi and Polymarket. No real orders, accounts, wallets or keys: every venue call is a keyless read-only request.

Full specification: [`SPEC.md`](SPEC.md). This README is finalized in the `FINAL` milestone.

## Setup (PowerShell, native Windows)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env   # optional; replay mode needs no keys
```

## Run

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m basis.cli --help
.venv\Scripts\python.exe -m basis.cli status
```
