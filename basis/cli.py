"""Basis CLI: `python -m basis.cli capture|cycle|eval|regress|find|status`.

Paper trading only. Every venue call is a keyless read-only request.
"""
from __future__ import annotations

import argparse
import sys
from typing import Callable, Sequence

from basis import __version__


def _not_implemented(name: str, milestone: str) -> Callable[[argparse.Namespace], int]:
    def run(_args: argparse.Namespace) -> int:
        print(f"basis {name}: not implemented yet (lands in {milestone})", file=sys.stderr)
        return 2

    return run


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
    c.set_defaults(func=_not_implemented("capture", "M1"))

    c = sub.add_parser("cycle", help="run one pipeline cycle (ingest, check, price, risk, route, record)")
    c.add_argument("--snapshot", default=None, help="snapshot id under data/snapshots (replay mode)")
    c.add_argument("--pair", default=None, help="only run this pair_id")
    c.set_defaults(func=_not_implemented("cycle", "M4"))

    c = sub.add_parser("eval", help="compare human prelabels against verifier labels")
    c.add_argument("--snapshot", default=None)
    c.set_defaults(func=_not_implemented("eval", "M7"))

    c = sub.add_parser("regress", help="run known-divergence regression + scripted safety cases")
    c.set_defaults(func=_not_implemented("regress", "M7"))

    c = sub.add_parser("find", help="discover candidate markets on both venues by keyword")
    c.add_argument("query", nargs="+", help="search words")
    c.add_argument("--limit", type=int, default=10)
    c.set_defaults(func=_not_implemented("find", "M1"))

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
