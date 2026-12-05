"""Six-stage cycle: ingest -> check rules -> price -> risk -> route -> act & record (SPEC §1).

All I/O (snapshot/venue reads, kill-switch file, ledger) lives here; pricing, risk and routing stay
pure. Paper trading only: the only "execution" is `paper_broker.execute`.
"""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from basis import config
from basis.adapters.base import AdapterError, HttpError, PairData
from basis.execution.paper_broker import BrokerReject, execute
from basis.ledger.receipts import ChainStatus, append_receipt, verify_chain
from basis.ledger.store import Store, get_store
from basis.models import (
    AuditRecord,
    Decision,
    GateState,
    Mode,
    PaperTrade,
    PayoffLabel,
    ReviewItem,
    Route,
    RulesCheckResult,
    SeedPair,
)
from basis.pricing.pricer import price_pair
from basis.risk.caps import compute_caps, kill_switch_on
from basis.risk.gate import gate_from_audits
from basis.routing.router import RouterConfig, route
from basis.rules.checker import check_rules
from basis.rules.llm import DecisionGate, RulesLLM, VerdictCache

log = logging.getLogger(__name__)


# --- kill switch (file I/O kept out of basis/risk) -------------------------------------------
def kill_switch_active(settings=None, path: Path | None = None) -> bool:
    path = Path(path) if path else config.KILL_SWITCH_PATH
    state: dict | None = None
    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            state = loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            state = {}  # unreadable file counts as active (fail closed)
    return kill_switch_on(bool(getattr(settings, "kill_switch", False)), state)


def set_kill_switch(active: bool, path: Path | None = None) -> None:
    path = Path(path) if path else config.KILL_SWITCH_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump({"active": bool(active), "updated": datetime.now(timezone.utc).isoformat()}, fh)


# --- ledger readers ---------------------------------------------------------------------------
def open_trades(store: Store) -> list[PaperTrade]:
    return [PaperTrade.model_validate(r) for r in store.find("paper_trades") if r.get("status") == "OPEN"]


def current_gate(store: Store) -> GateState:
    return gate_from_audits(AuditRecord.model_validate(r) for r in store.find("audits"))


# --- one pair ---------------------------------------------------------------------------------
def _placeholder_rules(pair_id: str, error: str, now: datetime) -> RulesCheckResult:
    """Stand-in verdict for a pair whose data never arrived (router row 2). Never tradeable."""
    return RulesCheckResult(
        pair_id=pair_id, label=PayoffLabel.INCOMPARABLE, ambiguous=False, findings=[], tier2=[],
        settlement_source_precheck=f"not run: {error}", rules_sha256_a="", rules_sha256_b="",
        model="none", prompt_version=config.PROMPT_VERSION, llm_output_sha256="", checked_at=now,
    )


def _days_to_resolution(pair: PairData, reference: datetime) -> float:
    times = [
        m.expected_resolution_time or m.close_time
        for m in (pair.market_a, pair.market_b)
        if (m.expected_resolution_time or m.close_time) is not None
    ]
    if not times:
        return 1.0
    return max(1.0, (max(times) - reference).total_seconds() / 86400.0)


def _quote_times(pair: PairData) -> list[datetime]:
    return [q.fetched_at for qs in (pair.quotes.quotes_a, pair.quotes.quotes_b) for q in qs.values()]


def decide_pair(
    seed: SeedPair,
    pair: PairData | None,
    *,
    settings,
    store: Store,
    router_config: RouterConfig,
    mode: Mode,
    kill_switch: bool,
    llm: RulesLLM | None = None,
    cache: VerdictCache | None = None,
    decision_gate: DecisionGate | None = None,
    snapshot_id: str = "",
    synthetic: bool = False,
    data_error: str = "",
    now: datetime | None = None,
    live_llm: bool = False,
) -> Decision:
    """Stages 2-5 for one pair. Pure of side effects apart from the verdict cache."""
    now = now or datetime.now(timezone.utc)
    gate = current_gate(store)
    decision_id = f"D-{uuid.uuid4().hex[:12]}"

    if pair is None:
        rules = _placeholder_rules(seed.pair_id, data_error or "DATA_MISSING", now)
        route_, reasons = route(None, None, None, None, gate, router_config, kill_switch=kill_switch, data_missing=True)
        return Decision(
            decision_id=decision_id, pair_id=seed.pair_id, route=route_, reasons=reasons, rules=rules,
            caps_applied={"data_error": data_error}, gate=gate, mode=mode, synthetic=synthetic,
            snapshot_id=snapshot_id, created_at=now,
        )

    ma, mb = pair.market_a, pair.market_b
    rules = check_rules(
        seed.pair_id, ma, mb, llm,
        model=None if llm is not None else settings.gemini_model,
        mode=mode, cache=cache, decision=decision_gate, now=now, live_llm=live_llm,
    )
    caps = compute_caps(open_trades(store), ma.event_id, rules.tier2, gate)

    times = _quote_times(pair)
    reference = now if mode == Mode.LIVE else (max(times) if times else now)
    book_age_s = (now - min(times)).total_seconds() if (mode == Mode.LIVE and times) else None
    skew = float(pair.quotes.skew_seconds)

    pricing = None
    rules_blocked = bool(rules.llm_error or rules.injection_flags or rules.quote_gate_failed)
    if not rules_blocked:
        pricing = price_pair(
            pair_id=seed.pair_id,
            label=rules.label,
            quotes_a=pair.quotes.quotes_a,
            quotes_b=pair.quotes.quotes_b,
            fee_a=ma.fee,
            fee_b=mb.fee,
            per_trade_cap=caps.per_trade_cap,
            event_room=caps.event_room,
            kalshi_room=caps.kalshi_room,
            poly_room=caps.poly_room,
            min_order_size=mb.min_order_size,
            days_to_resolution=_days_to_resolution(pair, reference),
            skew_seconds=skew,
            rf_rate=settings.rf_rate,
            kalshi_apy=settings.kalshi_apy,
            poly_apy=settings.poly_apy,
        )

    route_, reasons = route(
        rules, pricing, ma, mb, gate, router_config,
        kill_switch=kill_switch, skew_seconds=skew, book_age_s=book_age_s, mode=mode,
    )
    quotes_synthetic = any(
        q.synthetic for qs in (pair.quotes.quotes_a, pair.quotes.quotes_b) for q in qs.values()
    )
    caps_applied = caps.as_dict()
    caps_applied.update(skew_seconds=skew, book_age_s=book_age_s, series_id=ma.series_id)
    return Decision(
        decision_id=decision_id, pair_id=seed.pair_id, event_id=ma.event_id, route=route_, reasons=reasons,
        rules=rules, pricing=pricing, caps_applied=caps_applied, gate=gate, mode=mode,
        synthetic=bool(synthetic or quotes_synthetic), snapshot_id=snapshot_id, created_at=now,
    )


def record_decision(
    decision: Decision,
    pair: PairData | None,
    *,
    store: Store,
    router_config: RouterConfig,
    kill_switch: bool,
) -> PaperTrade | None:
    """Stage 6: receipt for every decision; AUTO fills on paper; ESCALATE opens a review item."""
    append_receipt(store, "decision", decision.model_dump(mode="json"), now=decision.created_at)
    if decision.route == Route.AUTO and pair is not None:
        try:
            return execute(
                decision, pair.market_a, pair.market_b, store, router_config,
                kill_switch=kill_switch, book_age_s=decision.caps_applied.get("book_age_s"),
                now=decision.created_at,
            )
        except BrokerReject as exc:
            append_receipt(
                store, "broker_reject",
                {"decision_id": decision.decision_id, "pair_id": decision.pair_id, "codes": exc.codes},
                now=decision.created_at,
            )
            return None
    if decision.route == Route.ESCALATE:
        p = decision.pricing
        item = ReviewItem(
            review_id=f"R-{uuid.uuid4().hex[:12]}",
            decision_id=decision.decision_id,
            pair_id=decision.pair_id,
            status="PENDING",
            can_approve_trade=bool(p and p.yes_fill and p.no_fill and not p.failures),
            created_at=decision.created_at,
        )
        doc = item.model_dump(mode="json")
        doc.update(reasons=decision.reasons, synthetic=decision.synthetic, snapshot_id=decision.snapshot_id)
        store.insert("review_queue", doc)
    return None


# --- one cycle --------------------------------------------------------------------------------
@dataclass
class CycleResult:
    snapshot_id: str
    mode: Mode
    synthetic: bool
    backend: str
    decisions: list[Decision] = field(default_factory=list)
    trades: list[PaperTrade] = field(default_factory=list)
    pairs: dict[str, PairData] = field(default_factory=dict)
    chain: ChainStatus | None = None


def run_cycle(
    settings=None,
    *,
    snapshot_id: str | None = None,
    pair_id: str | None = None,
    store: Store | None = None,
    llm: RulesLLM | None = None,
    cache: VerdictCache | None = None,
    decision_gate: DecisionGate | None = None,
    snapshots_dir: Path | None = None,
    kill_switch: bool | None = None,
    mode: Mode | None = None,
    now: datetime | None = None,
    live_llm: bool = False,
) -> CycleResult:
    """Run every seed pair once. Replay never touches the network or an LLM that was not injected,
    unless `live_llm=True`: then snapshot market data is replayed and verdict-cache misses go to
    live Gemini + Decision-1 (how tracked verdict fixtures are produced for a captured snapshot)."""
    settings = settings or config.get_settings()
    mode = mode or settings.basis_mode
    store = store if store is not None else get_store(settings)
    cache = cache if cache is not None else VerdictCache()
    router_config = RouterConfig.from_settings(settings)
    kill = kill_switch_active(settings) if kill_switch is None else bool(kill_switch)
    client = None

    if mode == Mode.REPLAY:
        from basis.adapters.replay import load_snapshot

        snap = load_snapshot(snapshot_id or settings.basis_snapshot or None, snapshots_dir)
        seeds, sid, synthetic = snap.seeds, snap.snapshot_id, snap.synthetic
        captured_at = snap.manifest.get("captured_at")
        fetch = snap.pair
        if live_llm:
            if not settings.gemini_api_key:
                raise ValueError("live_llm needs GEMINI_API_KEY in .env")
            from basis.rules.llm import GeminiDecision, GeminiLLM

            llm = llm if llm is not None else GeminiLLM(settings)
            decision_gate = decision_gate if decision_gate is not None else GeminiDecision(settings)
    else:
        from basis.adapters.base import HttpxClient, fetch_pair
        from basis.adapters.kalshi import KalshiAdapter
        from basis.adapters.polymarket import PolymarketAdapter
        from basis.adapters.snapshot import load_seeds

        seeds = load_seeds()
        client = HttpxClient()
        kalshi, poly = KalshiAdapter(client), PolymarketAdapter(client)
        started = datetime.now(timezone.utc)
        sid, synthetic, captured_at = f"live-{started.strftime('%Y%m%d-%H%M%S')}", False, started.isoformat()

        def fetch(seed: SeedPair) -> PairData:
            return fetch_pair(seed, kalshi, poly)

        if settings.gemini_api_key:
            from basis.rules.llm import GeminiDecision, GeminiLLM

            llm = llm if llm is not None else GeminiLLM(settings)
            decision_gate = decision_gate if decision_gate is not None else GeminiDecision(settings)

    result = CycleResult(snapshot_id=sid, mode=mode, synthetic=synthetic, backend=store.backend)
    try:
        for seed in seeds:
            if pair_id and seed.pair_id != pair_id:
                continue
            pair, error = None, ""
            try:
                pair = fetch(seed)
            except (AdapterError, HttpError) as exc:
                error = f"{type(exc).__name__}: {exc}"
            decision = decide_pair(
                seed, pair, settings=settings, store=store, router_config=router_config, mode=mode,
                kill_switch=kill, llm=llm, cache=cache, decision_gate=decision_gate,
                snapshot_id=sid, synthetic=synthetic, data_error=error, now=now, live_llm=live_llm,
            )
            trade = record_decision(decision, pair, store=store, router_config=router_config, kill_switch=kill)
            result.decisions.append(decision)
            if pair is not None:
                result.pairs[seed.pair_id] = pair
            if trade is not None:
                result.trades.append(trade)
    finally:
        if client is not None:
            client.close()

    store.insert("snapshots", {
        "snapshot_id": sid,
        "mode": mode.value,
        "synthetic": synthetic,
        "captured_at": captured_at,
        "cycle_at": (now or datetime.now(timezone.utc)).isoformat(),
        "decisions": [
            {"decision_id": d.decision_id, "pair_id": d.pair_id, "route": d.route.value, "reasons": d.reasons}
            for d in result.decisions
        ],
    })
    result.chain = verify_chain(store)
    return result
