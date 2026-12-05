"""View-model helpers for the Streamlit dashboard (SPEC §12). No Streamlit imports: testable offline.

`app/Home.py` only lays these out. Everything shown comes from a `Decision`, the ledger, or a
snapshot; nothing here invents prices or rule text.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from basis import config
from basis.adapters.base import AdapterError, HttpError, PairData
from basis.adapters.replay import list_snapshots, load_snapshot
from basis.demo import DEMO_DIR, DEMO_MODEL, DEMO_SERIES, DEMO_SNAPSHOT_ID, ensure_demo_snapshot, is_demo_snapshot
from basis.ledger.receipts import verify_chain
from basis.ledger.store import Store
from basis.models import Decision, GateState, Mode, PaperTrade, PayoffLabel, PricingResult, Quote, Route, Side, Venue
from basis.pipeline import CycleResult, run_cycle
from basis.risk.gate import BREAK_EVEN_RATE, clopper_pearson_ub
from basis.rules.canonical import normalize

ROUTE_ORDER = {Route.AUTO: 0, Route.ESCALATE: 1, Route.BLOCK: 2}
ROUTE_COLOR = {Route.AUTO: "green", Route.ESCALATE: "orange", Route.BLOCK: "red"}
DEMO_LABEL = f"{DEMO_SNAPSHOT_ID} (SYNTHETIC demo)"
ZERO = Decimal("0")


# --- time -------------------------------------------------------------------------------------
def to_et(ts: datetime | str | None) -> datetime | None:
    if not ts:
        return None
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts)
        except ValueError:
            return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo

        return ts.astimezone(ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001 - Windows without tzdata: December is EST (UTC-5)
        return ts.astimezone(timezone(timedelta(hours=-5)))


# --- view state -------------------------------------------------------------------------------
@dataclass
class View:
    snapshot_id: str
    mode: Mode
    synthetic: bool
    captured_at: str | None = None
    decisions: list[Decision] = field(default_factory=list)
    pairs: dict[str, PairData] = field(default_factory=dict)


def provenance(view: View | None) -> tuple[str, str]:
    """(color, banner text). Synthetic always wins: it must never look like venue data."""
    if view is None:
        return "gray", "NO CYCLE YET — pick a snapshot and press Run Cycle (paper trades only)"
    if view.synthetic or any(d.synthetic for d in view.decisions):
        return "red", "SYNTHETIC REPLAY — invented or hand-edited data, not venue quotes (paper trades only)"
    if view.mode == Mode.REPLAY:
        et = to_et(view.captured_at)
        when = et.strftime("%H:%M:%S ET") if et else "time unknown"
        return "amber", f"REPLAY — captured {when}"
    return "green", "LIVE — read-only quotes, paper trades only"


def snapshot_choices(snapshots_dir: Path | None = None) -> list[str]:
    """Captured snapshots (newest first), then the built-in synthetic demo."""
    return list(reversed(list_snapshots(snapshots_dir))) + [DEMO_LABEL]


def _demo(choice: str | None) -> bool:
    return choice == DEMO_LABEL or is_demo_snapshot(choice)


def run(choice: str | None, mode: Mode, store: Store, pair_id: str | None = None) -> CycleResult:
    """Run one cycle for the sidebar selection. The synthetic demo replays scripted verdicts and
    allowlists its invented series for that replay only; real snapshots use the real settings."""
    settings = config.get_settings()
    if mode == Mode.LIVE:
        return run_cycle(settings, store=store, mode=Mode.LIVE, pair_id=pair_id)
    if _demo(choice):
        from basis.rules.llm import MockLLM

        ensure_demo_snapshot()
        allow = ",".join(sorted(settings.auto_series_allowlist_set | set(DEMO_SERIES)))
        demo_settings = settings.model_copy(update={"auto_series_allowlist": allow})
        return run_cycle(
            demo_settings, snapshot_id=DEMO_SNAPSHOT_ID, snapshots_dir=DEMO_DIR, store=store,
            llm=MockLLM([], model=DEMO_MODEL), mode=Mode.REPLAY, pair_id=pair_id,
        )
    return run_cycle(settings, snapshot_id=choice, store=store, mode=Mode.REPLAY, pair_id=pair_id)


def _captured_at(store: Store, snapshot_id: str) -> str | None:
    rows = store.find("snapshots", snapshot_id=snapshot_id)
    return rows[-1].get("captured_at") if rows else None


def view_from_result(result: CycleResult, store: Store) -> View:
    return View(
        snapshot_id=result.snapshot_id, mode=result.mode, synthetic=result.synthetic,
        captured_at=_captured_at(store, result.snapshot_id), decisions=list(result.decisions),
        pairs=dict(result.pairs),
    )


def merge(view: View, result: CycleResult) -> View:
    """Fold a single-pair re-run (Retry) into the current view."""
    fresh = {d.pair_id: d for d in result.decisions}
    view.decisions = [fresh.pop(d.pair_id, d) for d in view.decisions] + list(fresh.values())
    view.pairs.update(result.pairs)
    return view


def load_last(store: Store, snapshots_dir: Path | None = None) -> View | None:
    """Rebuild the most recent cycle from the ledger (survives a browser refresh)."""
    cycles = store.find("snapshots")
    if not cycles:
        return None
    last = cycles[-1]
    wanted = [d.get("decision_id") for d in last.get("decisions") or []]
    by_id = {}
    for r in store.find("receipts"):
        if r.get("kind") == "decision" and r.get("payload", {}).get("decision_id") in wanted:
            try:
                by_id[r["payload"]["decision_id"]] = Decision.model_validate(r["payload"])
            except ValueError:
                continue
    sid = str(last.get("snapshot_id") or "")
    view = View(
        snapshot_id=sid, mode=Mode(last.get("mode") or "replay"), synthetic=last.get("synthetic") is not False,
        captured_at=last.get("captured_at"), decisions=[by_id[i] for i in wanted if i in by_id],
    )
    try:
        snap = load_snapshot(sid, DEMO_DIR if is_demo_snapshot(sid) else snapshots_dir)
    except (OSError, ValueError):
        return view
    for seed in snap.seeds:
        try:
            view.pairs[seed.pair_id] = snap.pair(seed)
        except (AdapterError, HttpError):
            continue
    return view


def sort_decisions(decisions: list[Decision]) -> list[Decision]:
    def net(d: Decision) -> Decimal:
        return d.pricing.net_profit_total if d.pricing is not None else Decimal("-1e9")

    return sorted(decisions, key=lambda d: (ROUTE_ORDER[d.route], -net(d), d.pair_id))


def board_label(d: Decision) -> str:
    econ = f"net ${d.pricing.net_profit_total:.4f}" if d.pricing is not None else "unpriced"
    return f":{ROUTE_COLOR[d.route]}[**{d.route.value}**] {d.pair_id} · {', '.join(d.reasons)} · {econ}"


def receipt_for(store: Store, decision_id: str) -> dict | None:
    for r in store.find("receipts"):
        if r.get("kind") == "decision" and r.get("payload", {}).get("decision_id") == decision_id:
            return r
    return None


# --- badges -----------------------------------------------------------------------------------
def gate_pill(gate: GateState) -> str:
    tag = " [Illustrative]" if gate.illustrative else ""
    return (
        f"{gate.stage} · 95% UB: {gate.upper_bound_95 * 100:.1f}% vs {gate.break_even_rate * 100:.0f}%{tag}"
        f" (n={gate.n_audited}, k={gate.k_false_equiv})"
    )


def decision_badge(prob: float | None) -> str:
    """SPEC §16 `Decision-1 Calibrated Equiv Prob`. None means the gate did not run (e.g. replay)."""
    return "n/a" if prob is None else f"{prob * 100:.0f}%"


def precedent_badge(settings) -> str:
    """Local Jaccard is always on; Cognee is claimed only when enabled AND the package is installed."""
    if not settings.cognee_enabled:
        return "Precedents: Local"
    import importlib.util

    if importlib.util.find_spec("cognee") is None:
        return "Precedents: Local (COGNEE_ENABLED but cognee is not installed)"
    return "Precedents: Cognee + Local fallback"


def backend_badges(settings, store: Store) -> list[str]:
    gemini = f"Gemini: {settings.gemini_model}" if settings.gemini_api_key else "Gemini: no key (cached verdicts only)"
    return [
        f"Store: {store.backend}",
        precedent_badge(settings),
        gemini,
    ]


# --- rulebooks --------------------------------------------------------------------------------
_BLOCK_RE = re.compile(r"\s*(\[[A-Z_]+\])\s*")


def highlight_rules(rules_text: str, quotes: list[Quote | None]) -> str:
    """HTML-escaped normalized rules text with `<mark>` around verified quotes (offsets index the
    normalized text). Unverified quotes are never highlighted."""
    text = normalize(rules_text)
    spans = sorted(
        (q.start, q.end) for q in quotes
        if q is not None and q.verified and q.start is not None and q.end is not None and q.end <= len(text)
    )
    out, pos = [], 0
    for start, end in spans:
        if start < pos:  # overlapping quotes: extend the current mark
            if end > pos:
                out.append(f"<mark>{html.escape(text[pos:end])}</mark>")
                pos = end
            continue
        out.append(html.escape(text[pos:start]))
        out.append(f"<mark>{html.escape(text[start:end])}</mark>")
        pos = end
    out.append(html.escape(text[pos:]))
    body = _BLOCK_RE.sub(lambda m: f"<br><br><b>{m.group(1)}</b><br>", "".join(out))
    return body.removeprefix("<br><br>")


def quotes_for(decision: Decision, leg: str) -> list[Quote | None]:
    attr = "quote_a" if leg == "a" else "quote_b"
    return [getattr(f, attr) for f in decision.rules.findings] + [getattr(t, attr) for t in decision.rules.tier2]


def tier1_rows(decision: Decision) -> list[dict]:
    tick = lambda q: "verified" if q.verified else ("—" if not q.text.strip() else "NOT VERIFIED")  # noqa: E731
    return [
        {"dimension": f.dimension, "relation": f.relation.value, "Kalshi quote": f.quote_a.text,
         "A": tick(f.quote_a), "Polymarket quote": f.quote_b.text, "B": tick(f.quote_b), "why": f.explanation}
        for f in decision.rules.findings
    ]


# --- economics --------------------------------------------------------------------------------
def waterfall_rows(p: PricingResult) -> list[dict]:
    """gross -> Kalshi fee -> Polymarket fee -> carry -> net, as floating bars (floats for charting only)."""
    fees = {Venue.KALSHI: ZERO, Venue.POLYMARKET: ZERO}
    for fill in (p.yes_fill, p.no_fill):
        if fill is not None:
            fees[fill.venue] += fill.fee
    gross = p.net_profit_total + p.fees_total + p.carry_total
    steps = [("Gross edge", gross), ("Kalshi fee", -fees[Venue.KALSHI]),
             ("Polymarket fee", -fees[Venue.POLYMARKET]), ("Carry", -p.carry_total)]
    rows, running = [], ZERO
    for i, (name, amount) in enumerate(steps):
        rows.append({"order": i, "step": name, "amount": float(amount), "start": float(running),
                     "end": float(running + amount), "kind": "gain" if amount >= 0 else "cost"})
        running += amount
    rows.append({"order": len(steps), "step": "Net profit", "amount": float(p.net_profit_total), "start": 0.0,
                 "end": float(p.net_profit_total), "kind": "net" if p.net_profit_total > 0 else "loss"})
    return rows


def best_ask(pair: PairData, leg: str, side: Side) -> Decimal | None:
    quotes = pair.quotes.quotes_a if leg == "a" else pair.quotes.quotes_b
    q = quotes.get(side)
    return q.asks[0].price if q is not None and q.asks else None


def top_of_book_rows(pair: PairData) -> list[dict]:
    """Naive top-of-book gap for each structure, before fees and before any rules check."""
    rows = []
    for name, sa, sb in (("Kalshi YES + Polymarket NO", Side.YES, Side.NO), ("Kalshi NO + Polymarket YES", Side.NO, Side.YES)):
        a, b = best_ask(pair, "a", sa), best_ask(pair, "b", sb)
        gap = (Decimal("1") - a - b) if a is not None and b is not None else None
        rows.append({"structure": name, "Kalshi ask": str(a) if a is not None else "—",
                     "Polymarket ask": str(b) if b is not None else "—",
                     "apparent gap / contract": f"{gap:+.4f}" if gap is not None else "—"})
    return rows


def subset_payoff_rows(label: PayoffLabel, pair: PairData | None) -> list[dict]:
    """Payoff by state for the safe and the trap structure of a SUBSET pair ($ per contract pair)."""
    if label not in (PayoffLabel.SUBSET_A_IN_B, PayoffLabel.SUBSET_B_IN_A):
        return []
    narrow, wide = ("Kalshi", "Polymarket") if label == PayoffLabel.SUBSET_A_IN_B else ("Polymarket", "Kalshi")
    n_leg, w_leg = ("a", "b") if label == PayoffLabel.SUBSET_A_IN_B else ("b", "a")

    def cost(leg_yes: str, leg_no: str) -> str:
        if pair is None:
            return "—"
        y, n = best_ask(pair, leg_yes, Side.YES), best_ask(pair, leg_no, Side.NO)
        return f"{y + n:.4f}" if y is not None and n is not None else "—"

    return [
        {"structure": f"SAFE: {wide} YES + {narrow} NO", "top-of-book cost": cost(w_leg, n_leg),
         "both Yes": "$1", f"{wide} Yes only": "$2", "both No": "$1", "worst case": "$1"},
        {"structure": f"TRAP: {narrow} YES + {wide} NO", "top-of-book cost": cost(n_leg, w_leg),
         "both Yes": "$1", f"{wide} Yes only": "$0", "both No": "$1", "worst case": "$0"},
    ]


# --- ledger tab -------------------------------------------------------------------------------
def trade_rows(store: Store) -> list[dict]:
    rows = []
    for r in store.find("paper_trades"):
        if r.get("status") != "OPEN":
            continue
        t = PaperTrade.model_validate(r)
        rows.append({
            "trade": t.trade_id, "pair": t.pair_id, "by": t.approved_by, "contracts": str(t.contracts),
            "cost": f"{t.cost_total:.4f}", "fees": f"{t.fees_total:.4f}", "payout if normal": f"{t.payout_if_normal:.2f}",
            "synthetic": bool(r.get("synthetic")), "opened (ET)": (to_et(t.created_at) or t.created_at).strftime("%H:%M:%S"),
        })
    return rows


def exposure_rows(store: Store) -> list[dict]:
    """Open notional per event and per venue against the base (pilot, Tier 2 low) caps."""
    events: dict[str, Decimal] = {}
    venues = {Venue.KALSHI: ZERO, Venue.POLYMARKET: ZERO}
    for r in store.find("paper_trades"):
        if r.get("status") != "OPEN":
            continue
        t = PaperTrade.model_validate(r)
        for fill in (t.yes_fill, t.no_fill):
            venues[fill.venue] += fill.cost + fill.fee
            key = t.event_id or t.pair_id
            events[key] = events.get(key, ZERO) + fill.cost + fill.fee
    rows = [{"scope": "venue", "name": v.value, "open": float(x), "cap": float(config.VENUE_MAX_NOTIONAL)}
            for v, x in venues.items()]
    rows += [{"scope": "event", "name": k, "open": float(x), "cap": float(config.EVENT_MAX_NOTIONAL)}
             for k, x in sorted(events.items())]
    return rows


def cp_curve(n_max: int = 200, k: int = 0) -> list[dict]:
    return [{"n": n, "upper_bound_95": clopper_pearson_ub(n, k), "break_even": BREAK_EVEN_RATE}
            for n in range(1, n_max + 1)]


def suite_table() -> tuple[list[dict], int, bool]:
    """Regression & Safety Suite rows for Tab 3: (rows, AUTO false-equivalence count, all passed)."""
    from basis.regression import run_suite

    suite = run_suite(config.get_settings())
    return [r.as_dict() for r in suite.rows], suite.auto_count, suite.ok


def chain_text(store: Store) -> tuple[bool, str]:
    status = verify_chain(store)
    return status.ok, str(status)


def archive_ledger(store: Store) -> Path | None:
    """Move the JSONL ledger files into `data/ledger/archive/<ts>/` (nothing is deleted)."""
    ledger_dir = getattr(store, "dir", None)
    if ledger_dir is None or not Path(ledger_dir).is_dir():
        return None
    files = sorted(Path(ledger_dir).glob("*.jsonl"))
    if not files:
        return None
    dest = Path(ledger_dir) / "archive" / datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    dest.mkdir(parents=True, exist_ok=False)
    for f in files:
        f.replace(dest / f.name)
    return dest
