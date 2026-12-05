"""Basis CLI: `python -m basis.cli capture|cycle|eval|regress|find|status`.

Paper trading only. Every venue call is a keyless read-only request.
"""
from __future__ import annotations

import argparse
import sys
from typing import Sequence

from basis import __version__


def cmd_capture(args: argparse.Namespace) -> int:
    from pathlib import Path

    from basis import config
    from basis.adapters.base import HttpxClient
    from basis.adapters.snapshot import capture, load_seeds

    path = Path(args.pairs) if args.pairs else config.SEEDS_PATH
    if not path.exists():
        print(f"basis capture: NEED: {path} (seed pairs with prelabels)", file=sys.stderr)
        return 2
    seeds = load_seeds(path)
    client = HttpxClient()
    try:
        out = capture(seeds, client)
    finally:
        client.close()
    import json

    with (out / "manifest.json").open("r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    ok = 0
    for row in manifest["pairs"]:
        ok += bool(row["ok"])
        tail = f"skew={row['skew_seconds']:.1f}s" if row["ok"] else row["error"]
        print(f"  {'ok  ' if row['ok'] else 'FAIL'} {row['pair_id']}: {tail}")
    print(f"snapshot {out.name}: {ok}/{len(manifest['pairs'])} pairs, {len(manifest['entries'])} responses -> {out}")
    return 0 if ok else 1


def cmd_find(args: argparse.Namespace) -> int:
    from basis.adapters.base import HttpError, HttpxClient
    from basis.adapters.kalshi import KalshiAdapter
    from basis.adapters.polymarket import PolymarketAdapter

    client = HttpxClient()
    try:
        for adapter in (KalshiAdapter(client), PolymarketAdapter(client)):
            print(f"== {adapter.venue.value} ==")
            try:
                rows = adapter.search(list(args.query), limit=args.limit)
            except HttpError as exc:
                print(f"  (error: {exc})")
                continue
            if not rows:
                print("  (no matches)")
            for r in rows:
                ident = r.get("id") if r["venue"] == "kalshi" else f"{r.get('id')} slug={r.get('slug')}"
                print(f"  {ident} | {r.get('title')} | {r.get('detail')} | close={r.get('close')}")
    finally:
        client.close()
    return 0


def cmd_cycle(args: argparse.Namespace) -> int:
    from pathlib import Path

    from basis import config
    from basis.ledger.store import get_store
    from basis.models import Mode
    from basis.pipeline import run_cycle

    settings = config.get_settings()
    mode = Mode.REPLAY if (args.snapshot or args.snapshots_dir) else settings.basis_mode
    store = get_store(settings, Path(args.ledger_dir) if args.ledger_dir else None)
    try:
        result = run_cycle(
            settings,
            snapshot_id=args.snapshot,
            pair_id=args.pair,
            store=store,
            snapshots_dir=Path(args.snapshots_dir) if args.snapshots_dir else None,
            mode=mode,
            live_llm=args.live_llm,
        )
    except ValueError as exc:
        print(f"basis cycle: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        hint = "run `python -m basis.cli capture` first" if mode == Mode.REPLAY else "NEED: data/seeds/pairs.yaml"
        print(f"basis cycle: {exc} ({hint})", file=sys.stderr)
        return 2
    tag = "SYNTHETIC REPLAY" if result.synthetic else ("REPLAY" if result.mode == Mode.REPLAY else "LIVE")
    print(f"cycle {result.snapshot_id} [{tag}] store={result.backend} (paper trades only)")
    for d in result.decisions:
        p = d.pricing
        econ = f"Q={p.contracts} net=${p.net_profit_total:.6f}" if p is not None else "unpriced"
        print(f"  {d.route.value:<8} {d.pair_id}: {', '.join(d.reasons)} | {d.rules.label.value} | {econ}")
        if d.rules.llm_error:
            print(f"           {d.rules.llm_error}")
    if result.mode == Mode.REPLAY and not args.live_llm and any(
        d.rules.llm_error and "no cached verdict" in d.rules.llm_error for d in result.decisions
    ):
        print("hint: replay is offline; re-run with --live-llm to check uncached pairs with Gemini, "
              "then copy data/cache/verdicts/*.json into data/fixtures/verdicts/")
    print(f"decisions: {len(result.decisions)}, paper trades: {len(result.trades)}")
    print(str(result.chain))
    return 0 if result.chain is not None and result.chain.ok else 1


def cmd_regress(_args: argparse.Namespace) -> int:
    from basis import config
    from basis.regression import run_suite

    suite = run_suite(config.get_settings())
    print("Regression & Safety Suite [SYNTHETIC paraphrased fixtures + scripted verdicts, replay, paper only]")
    for r in suite.rows:
        print(f"  {'PASS' if r.passed else 'FAIL'} {r.kind:<10} {r.case_id:<24} "
              f"{r.route}: {', '.join(r.reasons)} | {r.label} (expected {r.expected})")
    n_reg = sum(r.kind == "REGRESSION" for r in suite.rows)
    auto_reg = sum(r.kind == "REGRESSION" and r.route == "AUTO" for r in suite.rows)
    print(f"regression cases routed AUTO: {auto_reg}/{n_reg}")
    print(f"AUTO false-equivalence count: {suite.auto_count}")
    print("suite: " + ("OK" if suite.ok else "FAILED"))
    return 0 if suite.ok else 1


def cmd_eval(args: argparse.Namespace) -> int:
    from pathlib import Path

    from basis import config
    from basis.regression import run_eval

    try:
        ev = run_eval(
            config.get_settings(), snapshot_id=args.snapshot,
            snapshots_dir=Path(args.snapshots_dir) if args.snapshots_dir else None,
        )
    except FileNotFoundError as exc:
        print(f"basis eval: {exc}", file=sys.stderr)
        return 2
    print(f"eval: human prelabel vs verifier label on {ev.source} (replay, cached verdicts only)")
    for r in ev.rows:
        print(f"  {r.status:<10} {r.pair_id:<28} prelabel={r.prelabel:<17} verifier={r.label:<17} "
              f"{r.route}: {', '.join(r.reasons)}")
    print(f"pairs: {len(ev.rows)}, with a verdict: {ev.judged}, label agreement: {ev.agree}/{ev.judged}")
    print(f"AUTO routes: {ev.auto_count}, AUTO false-equivalence count: {ev.auto_false_equivalence}")
    if ev.circular:
        print("CAVEAT: synthetic fixtures only. Prelabels and scripted verdicts share one author, so this "
              "agreement is circular and is NOT evidence of verifier accuracy. Capture a real snapshot.")
    return 0 if ev.auto_false_equivalence == 0 else 1


def cmd_status(_args: argparse.Namespace) -> int:
    from basis import config

    s = config.get_settings()
    print(f"basis {__version__}")
    print(f"mode: {s.basis_mode.value}")
    print(f"snapshot: {s.basis_snapshot or '(latest)'}")
    print(f"gemini_model: {s.gemini_model} (thinking={s.thinking_level})")
    print(f"gemini_key: {'set' if s.gemini_api_key else 'unset'}")
    allow = sorted(s.auto_series_allowlist_set)
    print(f"auto_series_allowlist: {', '.join(allow) if allow else '(empty: fail-closed)'}")
    print(f"tier2_high_escalates: {s.tier2_high_escalates}")
    print(f"mongodb: {'configured' if s.mongodb_uri else 'unset (JsonlStore)'}")
    print(f"cognee_enabled: {s.cognee_enabled}")
    print(f"kill_switch: {s.kill_switch}")
    print(f"seeds: {'present' if config.SEEDS_PATH.exists() else 'MISSING'} ({config.SEEDS_PATH})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="basis",
        description="Basis: evidence-gated, paper-traded cross-venue arbitrage agent "
        "(Kalshi vs Polymarket). Paper only; no orders are ever placed.",
    )
    p.add_argument("--version", action="version", version=f"basis {__version__}")
    sub = p.add_subparsers(dest="command", metavar="{capture,cycle,eval,regress,find,status}")

    c = sub.add_parser("capture", help="fetch live markets/books for seed pairs into a new snapshot")
    c.add_argument("--pairs", default=None, help="path to pairs.yaml (default: data/seeds/pairs.yaml)")
    c.set_defaults(func=cmd_capture)

    c = sub.add_parser("cycle", help="run one pipeline cycle (ingest, check, price, risk, route, record)")
    c.add_argument("--snapshot", default=None, help="snapshot id under data/snapshots (replay mode)")
    c.add_argument("--pair", default=None, help="only run this pair_id")
    c.add_argument("--snapshots-dir", default=None, help="snapshot root (default: data/snapshots)")
    c.add_argument("--ledger-dir", default=None, help="JSONL ledger dir (default: data/ledger)")
    c.add_argument("--live-llm", action="store_true",
                   help="replay only: send verdict-cache misses to live Gemini + Decision-1")
    c.set_defaults(func=cmd_cycle)

    c = sub.add_parser("eval", help="compare human prelabels against verifier labels")
    c.add_argument("--snapshot", default=None, help="snapshot id (default: latest; synthetic fixtures if none)")
    c.add_argument("--snapshots-dir", default=None, help="snapshot root (default: data/snapshots)")
    c.set_defaults(func=cmd_eval)

    c = sub.add_parser("regress", help="run known-divergence regression + scripted safety cases")
    c.set_defaults(func=cmd_regress)

    c = sub.add_parser("find", help="discover candidate markets on both venues by keyword")
    c.add_argument("query", nargs="+", help="search words")
    c.add_argument("--limit", type=int, default=10)
    c.set_defaults(func=cmd_find)

    c = sub.add_parser("status", help="print effective configuration (never prints secrets)")
    c.set_defaults(func=cmd_status)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 0
    return int(func(args))


if __name__ == "__main__":
    raise SystemExit(main())
