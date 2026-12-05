"""Human review + precedent memory (SPEC §11, §14 M6 gate). Offline, on the SYNTHETIC demo snapshot."""
from __future__ import annotations

import asyncio
import sys
import types
import uuid
from datetime import datetime, timezone

import pytest

from basis import config, dashboard as dash, demo
from basis.config import offline_settings
from basis.ledger.receipts import verify_chain
from basis.ledger.store import JsonlStore
from basis.models import Mode, PayoffLabel, Precedent, Relation, Route
from basis.pipeline import record_decision
from basis.review import precedents as prec
from basis.review import queue as rq
from basis.routing import reasons as R
from basis.routing.router import RouterConfig

SUBSET = "demo-subset-gulls-margin"
AUTO = "demo-auto-gulls-owls"


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "get_settings", lambda: offline_settings())
    monkeypatch.setattr(config, "KILL_SWITCH_PATH", tmp_path / "state" / "kill_switch.json")
    monkeypatch.setattr("basis.ledger.store.LEDGER_DIR", tmp_path / "ledger")
    monkeypatch.setattr("basis.rules.llm.CACHE_VERDICTS_DIR", tmp_path / "cache")
    monkeypatch.setattr("basis.rules.llm.VERDICTS_DIR", tmp_path / "verdicts")
    monkeypatch.setattr(demo, "VERDICTS_DIR", tmp_path / "verdicts")
    monkeypatch.setattr(demo, "DEMO_DIR", tmp_path / "demo")
    monkeypatch.setattr(dash, "DEMO_DIR", tmp_path / "demo")
    monkeypatch.setattr("basis.adapters.replay.SNAPSHOTS_DIR", tmp_path / "snapshots")
    import streamlit as st

    st.cache_resource.clear()  # Home.py caches its store; never reuse one from another test
    st.cache_data.clear()      # Tab 3 caches the regression suite table
    return tmp_path


def cfg() -> RouterConfig:
    return RouterConfig.from_settings(offline_settings())


def cycle(store):
    result = dash.run(dash.DEMO_LABEL, Mode.REPLAY, store)
    return result, {d.pair_id: d for d in result.decisions}


def item_for(store, decision_id):
    return [r for r in rq.pending(store) if r["decision_id"] == decision_id][0]


def kinds(store):
    return [r["kind"] for r in store.find("receipts")]


# --- M6 gate ----------------------------------------------------------------------------------
def test_gate_approve_escalation_fills_writes_precedent_and_receipt_then_recalls(sandbox):
    store = JsonlStore()
    result, d = cycle(store)
    sub, pair = d[SUBSET], result.pairs[SUBSET]
    assert sub.route == Route.ESCALATE and R.LABEL_SUBSET in sub.reasons
    item = item_for(store, sub.decision_id)
    assert item["can_approve_trade"] is True
    label = rq.effective_label(sub.rules)
    assert label == PayoffLabel.SUBSET_A_IN_B and rq.approval_blockers(sub, label) == []
    trades_before = len(store.find("paper_trades"))

    memory = prec.PrecedentMemory(store)
    out = rq.submit(
        store, item["review_id"], "approve", router_config=cfg(), kill_switch=False,
        market_a=pair.market_a, market_b=pair.market_b, note="safe structure only",
        key_difference="Kalshi needs a 10+ margin; Polymarket pays on any win.", category=pair.seed.category,
        memory=memory,
    )
    # fills the trade
    assert out.trade is not None and out.trade.approved_by == "human" and out.trade.decision_id == sub.decision_id
    rows = store.find("paper_trades")
    assert len(rows) == trades_before + 1 and rows[-1]["paper"] is True and rows[-1]["synthetic"] is True
    # writes the precedent
    stored = store.find("precedents")
    assert len(stored) == 1 and stored[0]["precedent_id"] == out.precedent.precedent_id
    assert out.precedent.human_label == PayoffLabel.SUBSET_A_IN_B and out.precedent.quotes
    assert out.memory_backend == "Local"
    # writes the receipt, chain still verifies
    assert kinds(store)[-2:] == ["paper_trade", "review_outcome"]
    payload = out.receipt["payload"]
    assert payload["status"] == "APPROVED" and payload["trade_id"] == out.trade.trade_id
    assert payload["precedent_id"] == out.precedent.precedent_id and payload["synthetic"] is True
    assert verify_chain(store).ok
    # closes the item
    assert rq.load_item(store, item["review_id"]).status == "APPROVED"
    assert all(r["review_id"] != item["review_id"] for r in rq.pending(store))
    with pytest.raises(rq.ReviewError):
        rq.submit(store, item["review_id"], "approve", router_config=cfg(), kill_switch=False,
                  market_a=pair.market_a, market_b=pair.market_b)

    # next similar pair recalls it
    result2, d2 = cycle(store)
    pair2 = result2.pairs[SUBSET]
    query = prec.query_for(d2[SUBSET], pair2.market_a.title, pair2.market_b.title, pair2.seed.category)
    recall = memory.recall(query)
    assert recall.backend == "Local" and recall.precedents[0].precedent_id == out.precedent.precedent_id
    assert recall.scores[0] > 0.2
    similar = "Will the Harbor City Gulls win by 10 or more points? Gulls win by any margin LABEL_SUBSET"
    assert memory.recall(similar).precedents[0].precedent_id == out.precedent.precedent_id
    assert memory.recall("federal reserve interest rate decision in march").precedents == []
    assert memory.recall(query, exclude_pair_id=SUBSET).precedents == []


def test_reject_writes_precedent_and_receipt_but_no_trade(sandbox):
    store = JsonlStore()
    result, d = cycle(store)
    sub, pair = d[SUBSET], result.pairs[SUBSET]
    item = item_for(store, sub.decision_id)
    n = len(store.find("paper_trades"))
    out = rq.submit(store, item["review_id"], "reject", router_config=cfg(), kill_switch=False,
                    market_a=pair.market_a, market_b=pair.market_b, note="margin risk not worth it")
    assert out.trade is None and len(store.find("paper_trades")) == n
    assert out.receipt["payload"]["status"] == "REJECTED" and out.receipt["payload"]["trade_id"] is None
    assert out.precedent.key_difference == "margin risk not worth it"
    assert rq.load_item(store, item["review_id"]).status == "REJECTED" and verify_chain(store).ok


def test_kill_switch_blocks_human_approval_and_leaves_item_pending(sandbox):
    store = JsonlStore()
    result, d = cycle(store)
    sub, pair = d[SUBSET], result.pairs[SUBSET]
    item = item_for(store, sub.decision_id)
    n = len(store.find("paper_trades"))
    with pytest.raises(rq.ReviewError, match="KILL_SWITCH"):
        rq.submit(store, item["review_id"], "approve", router_config=cfg(), kill_switch=True,
                  market_a=pair.market_a, market_b=pair.market_b)
    assert len(store.find("paper_trades")) == n and store.find("precedents") == []
    assert kinds(store)[-1] == "broker_reject" and rq.load_item(store, item["review_id"]).status == "PENDING"
    # a rulebook that changed since the verdict is refused too
    changed = pair.market_b.model_copy(update={"rules_sha256": "f" * 64})
    with pytest.raises(rq.ReviewError, match="RULES_CHANGED"):
        rq.submit(store, item["review_id"], "approve", router_config=cfg(), kill_switch=False,
                  market_a=pair.market_a, market_b=changed)
    assert len(store.find("paper_trades")) == n and verify_chain(store).ok


# --- dim-by-dim AMBIGUOUS resolution -----------------------------------------------------------
def ambiguous_escalation(store, result, d):
    """The demo AUTO pair re-recorded as if the verifier had left `cutoff_time` UNCLEAR."""
    base, pair = d[AUTO], result.pairs[AUTO]
    findings = [
        f.model_copy(update={"relation": Relation.UNCLEAR}) if f.dimension == "cutoff_time" else f
        for f in base.rules.findings
    ]
    rules = base.rules.model_copy(update={"findings": findings, "label": PayoffLabel.AMBIGUOUS, "ambiguous": True})
    amb = base.model_copy(update={
        "decision_id": f"D-{uuid.uuid4().hex[:12]}", "rules": rules, "route": Route.ESCALATE,
        "reasons": [R.LABEL_AMBIGUOUS],
    })
    record_decision(amb, pair, store=store, router_config=cfg(), kill_switch=False)
    return amb, pair, item_for(store, amb.decision_id)


def test_ambiguous_needs_every_unclear_dimension_resolved_before_approval(sandbox):
    store = JsonlStore()
    result, d = cycle(store)
    amb, pair, item = ambiguous_escalation(store, result, d)
    assert rq.unclear_dimensions(amb.rules) == ["cutoff_time"]
    assert rq.effective_label(amb.rules) == PayoffLabel.AMBIGUOUS
    assert rq.effective_label(amb.rules, {"cutoff_time": Relation.UNCLEAR}) == PayoffLabel.AMBIGUOUS
    assert rq.effective_label(amb.rules, {"cutoff_time": Relation.DIFFERENT}) == PayoffLabel.INCOMPARABLE
    assert rq.effective_label(amb.rules, {"cutoff_time": Relation.A_NARROWER}) == PayoffLabel.SUBSET_A_IN_B
    assert rq.effective_label(amb.rules, {"cutoff_time": Relation.SAME}) == PayoffLabel.EQUIVALENT_NORMAL
    # a reviewer cannot overwrite a dimension the verifier already settled with verified quotes
    assert rq.effective_label(amb.rules, {"event_definition": Relation.DIFFERENT}) == PayoffLabel.AMBIGUOUS
    assert rq.effective_label(d[SUBSET].rules, {"event_definition": Relation.SAME}) == PayoffLabel.SUBSET_A_IN_B

    kw = dict(router_config=cfg(), kill_switch=False, market_a=pair.market_a, market_b=pair.market_b)
    n = len(store.find("paper_trades"))
    with pytest.raises(rq.ReviewError, match="AMBIGUOUS is not tradeable"):
        rq.submit(store, item["review_id"], "approve", **kw)
    with pytest.raises(rq.ReviewError, match="INCOMPARABLE is not tradeable"):
        rq.submit(store, item["review_id"], "approve", resolved_dimensions={"cutoff_time": "DIFFERENT"}, **kw)
    with pytest.raises(rq.ReviewError, match="re-run the cycle"):  # priced as equivalent, resolved to subset
        rq.submit(store, item["review_id"], "approve", resolved_dimensions={"cutoff_time": "A_NARROWER"}, **kw)
    assert len(store.find("paper_trades")) == n and store.find("precedents") == []
    assert rq.load_item(store, item["review_id"]).status == "PENDING"

    out = rq.submit(store, item["review_id"], "approve", resolved_dimensions={"cutoff_time": "SAME"}, **kw)
    assert out.label == PayoffLabel.EQUIVALENT_NORMAL and out.trade is not None
    assert out.receipt["payload"]["verifier_label"] == "AMBIGUOUS"
    assert out.receipt["payload"]["reviewer_label"] == "EQUIVALENT_NORMAL"
    assert out.receipt["payload"]["resolved_dimensions"] == {"cutoff_time": "SAME"}
    saved = rq.load_item(store, item["review_id"])
    assert saved.status == "APPROVED" and saved.resolved_dimensions == {"cutoff_time": Relation.SAME}
    assert saved.reviewer_label == PayoffLabel.EQUIVALENT_NORMAL and verify_chain(store).ok


def test_missing_dimension_counts_as_unclear(sandbox):
    store = JsonlStore()
    _, d = cycle(store)
    rules = d[AUTO].rules
    cut = rules.model_copy(update={"findings": [f for f in rules.findings if f.dimension != "cutoff_time"]})
    assert rq.unclear_dimensions(cut) == ["cutoff_time"]
    assert rq.effective_label(cut) == PayoffLabel.AMBIGUOUS
    assert rq.effective_label(cut, {"cutoff_time": Relation.SAME}) == PayoffLabel.EQUIVALENT_NORMAL


# --- local Jaccard -----------------------------------------------------------------------------
def P(pid, title, label=PayoffLabel.SUBSET_A_IN_B, diff="", pair="p"):
    return Precedent(precedent_id=pid, pair_id=pair, category="sports", title_a=title, title_b=title,
                     human_label=label, key_difference=diff, quotes=[],
                     created_at=datetime(2026, 12, 5, tzinfo=timezone.utc))


def test_jaccard_ranking_is_pure_and_bounded():
    assert prec.jaccard(prec.tokens("Gulls beat Owls"), prec.tokens("gulls BEAT owls!")) == 1.0
    assert prec.jaccard(prec.tokens(""), prec.tokens("x")) == 0.0
    rows = [P("P-1", "Gulls win by ten points margin"), P("P-2", "Fed cuts rates in March"),
            P("P-3", "Gulls win game"), P("P-4", "Gulls win title"), P("P-5", "Gulls win cup")]
    ranked = prec.rank_local(rows, "Gulls win by ten points margin sports")
    assert [p.precedent_id for p, _ in ranked][0] == "P-1" and len(ranked) == 3
    assert "P-2" not in [p.precedent_id for p, _ in ranked]
    assert all(0.0 < s <= 1.0 for _, s in ranked)
    assert prec.precedent_text(rows[0]).startswith("[PRECEDENT_ID:P-1] ")


# --- Cognee adapter (fake module: the real package is an optional extra) ----------------------
def fake_cognee(monkeypatch, recall_result=None, delay=0.0, fail=False):
    calls = {"remember": [], "recall": [], "serve": []}
    mod = types.ModuleType("cognee")

    class SearchType:
        CHUNKS = "CHUNKS"

    async def remember(text, **kw):
        await asyncio.sleep(delay)
        if fail:
            raise RuntimeError("boom")
        calls["remember"].append((text, kw))

    async def recall(**kw):
        await asyncio.sleep(delay)
        if fail:
            raise RuntimeError("boom")
        calls["recall"].append(kw)
        return recall_result or []

    async def serve(**kw):
        calls["serve"].append(kw)

    mod.SearchType, mod.remember, mod.recall, mod.serve = SearchType, remember, recall, serve
    monkeypatch.setitem(sys.modules, "cognee", mod)
    for name in ("LLM_PROVIDER", "LLM_MODEL", "LLM_API_KEY", "EMBEDDING_PROVIDER", "EMBEDDING_MODEL", "EMBEDDING_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return calls


def test_cognee_adapter_call_shape_and_id_matching(tmp_path, monkeypatch):
    import os

    chunks = [{"text": "[PRECEDENT_ID:P-2] fed"}, "[PRECEDENT_ID:P-1] gulls", {"text": "[PRECEDENT_ID:P-GONE] x"}]
    calls = fake_cognee(monkeypatch, recall_result=chunks)
    store = JsonlStore(tmp_path)
    settings = offline_settings(cognee_enabled=True, gemini_api_key="k-test")
    memory = prec.PrecedentMemory(store, settings)
    assert memory.cognee is not None
    assert memory.remember(P("P-1", "Gulls win")) == "Local+Cognee"
    assert memory.remember(P("P-2", "Fed cuts")) == "Local+Cognee"
    text, kw = calls["remember"][0]
    assert text.startswith("[PRECEDENT_ID:P-1] ") and kw == {"dataset_name": "basis_precedents", "self_improvement": False}
    assert os.environ["LLM_PROVIDER"] == "gemini" and os.environ["EMBEDDING_PROVIDER"] == "gemini"
    assert os.environ["EMBEDDING_MODEL"] == "gemini/gemini-embedding-001" and os.environ["LLM_API_KEY"] == "k-test"

    got = memory.recall("gulls")
    assert got.backend == "Cognee" and [p.precedent_id for p in got.precedents] == ["P-2", "P-1"]
    assert calls["recall"][0] == {"query_text": "gulls", "datasets": ["basis_precedents"],
                                  "query_type": "CHUNKS", "top_k": 3}
    assert calls["serve"] == []
    assert len(store.find("precedents")) == 2  # typed rows are always in the store


def test_cognee_local_adapter_with_cloud_creds_uses_serve(tmp_path, monkeypatch):
    calls = fake_cognee(monkeypatch)
    settings = offline_settings(cognee_enabled=True, cognee_service_url="https://c.test", cognee_api_key="ck")
    memory = prec.PrecedentMemory(JsonlStore(tmp_path), cognee=prec.CogneeMemory(settings))
    memory.remember(P("P-1", "Gulls win"))
    memory.remember(P("P-2", "Gulls lose"))
    assert calls["serve"] == [{"url": "https://c.test", "api_key": "ck"}]  # once


def test_cognee_cloud_http_adapter_needs_no_cognee_package(tmp_path, monkeypatch):
    import json

    import httpx

    monkeypatch.setitem(sys.modules, "cognee", None)  # the wheel is not installed
    seen, fail = [], {"on": False}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if fail["on"]:
            return httpx.Response(500, json={"error": "boom"})
        if request.url.path == "/api/v1/search":
            return httpx.Response(200, json=[{"text": "[PRECEDENT_ID:P-2] fed"}, {"text": "[PRECEDENT_ID:P-1] gulls"}])
        return httpx.Response(200, json={"status": "ok"})

    settings = offline_settings(cognee_enabled=True, cognee_service_url="https://c.test/api/", cognee_api_key="ck")
    auto = prec.PrecedentMemory(JsonlStore(tmp_path / "auto"), settings)
    assert isinstance(auto.cognee, prec.CogneeCloudMemory) and auto.cognee.base_url == "https://c.test"
    assert auto.cognee.timeout_s == 15.0

    store = JsonlStore(tmp_path)
    cloud = prec.CogneeCloudMemory(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    memory = prec.PrecedentMemory(store, cognee=cloud)
    assert memory.remember(P("P-1", "Gulls win")) == "Local+Cognee"
    assert memory.remember(P("P-2", "Fed cuts")) == "Local+Cognee"
    add, cognify = seen[0], seen[1]
    assert [r.url.path for r in seen] == ["/api/v1/add", "/api/v1/cognify"] * 2
    assert all(r.method == "POST" and r.headers["X-Api-Key"] == "ck" for r in seen)
    assert add.headers["content-type"].startswith("multipart/form-data")
    body = add.content.decode("utf-8")
    assert 'name="datasetName"' in body and "basis_precedents" in body
    assert 'name="data"' in body and "[PRECEDENT_ID:P-1] " in body
    assert json.loads(cognify.content)["datasets"] == ["basis_precedents"]

    got = memory.recall("gulls")
    assert got.backend == "Cognee" and [p.precedent_id for p in got.precedents] == ["P-2", "P-1"]
    assert seen[-1].url.path == "/api/v1/search"
    assert json.loads(seen[-1].content) == {
        "searchType": "CHUNKS", "datasets": ["basis_precedents"], "query": "gulls", "topK": 3}

    fail["on"] = True  # HTTP error -> silent local Jaccard fallback, typed row still stored
    assert memory.remember(P("P-3", "Gulls win by ten")) == "Local"
    got = memory.recall("Gulls win by ten")
    assert got.backend == "Local" and got.precedents[0].precedent_id == "P-3"

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    down = prec.PrecedentMemory(store, cognee=prec.CogneeCloudMemory(
        settings, client=httpx.Client(transport=httpx.MockTransport(refuse))))
    assert down.recall("Gulls win by ten").backend == "Local"


def test_cognee_error_timeout_or_absence_falls_back_to_local(tmp_path, monkeypatch):
    store = JsonlStore(tmp_path)
    fake_cognee(monkeypatch, fail=True)
    memory = prec.PrecedentMemory(store, offline_settings(cognee_enabled=True))
    assert memory.remember(P("P-1", "Gulls win by ten")) == "Local"
    got = memory.recall("Gulls win by ten")
    assert got.backend == "Local" and got.precedents[0].precedent_id == "P-1"

    fake_cognee(monkeypatch, delay=5.0)
    slow = prec.PrecedentMemory(store, cognee=prec.CogneeMemory(offline_settings(cognee_enabled=True), timeout_s=0.2))
    started = datetime.now(timezone.utc)
    assert slow.recall("Gulls win by ten").backend == "Local"
    assert (datetime.now(timezone.utc) - started).total_seconds() < 3
    with pytest.raises(TimeoutError):
        prec.run_with_timeout(lambda: asyncio.sleep(5), 0.1)

    monkeypatch.setitem(sys.modules, "cognee", None)  # import cognee -> ImportError
    absent = prec.PrecedentMemory(store, offline_settings(cognee_enabled=True))
    assert absent.remember(P("P-9", "Owls win")) == "Local" and absent.recall("Owls win").backend == "Local"
    assert prec.PrecedentMemory(store, offline_settings()).cognee is None


# --- Beat 3 through the real dashboard (headless) ---------------------------------------------
def test_streamlit_review_tab_approve_then_recall(sandbox):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    home = Path(__file__).resolve().parent.parent / "app" / "Home.py"
    at = AppTest.from_file(str(home), default_timeout=60).run()
    at.button(key="run_cycle").click().run()
    assert not at.exception
    store = JsonlStore()
    assert len(store.find("paper_trades")) == 1 and len(rq.pending(store)) == 1
    assert any("No similar precedent recorded yet." in c.value for c in at.caption)

    approve = [b for b in at.button if str(b.key).startswith("approve_")]
    assert len(approve) == 1 and approve[0].disabled is False
    approve[0].click().run()
    assert not at.exception
    assert any(s.value.startswith("APPROVED: demo-subset-gulls-margin as SUBSET_A_IN_B") for s in at.success)
    trades = store.find("paper_trades")
    assert len(trades) == 2 and trades[-1]["approved_by"] == "human"
    assert len(store.find("precedents")) == 1 and rq.pending(store) == [] and verify_chain(store).ok
    pid = store.find("precedents")[0]["precedent_id"]

    at.button(key="run_cycle").click().run()            # the next similar pair recalls it
    assert not at.exception
    assert any(pid in m.value and "Jaccard" in m.value for m in at.markdown)
    reject = [b for b in at.button if str(b.key).startswith("reject_")]
    reject[0].click().run()
    assert not at.exception and any(s.value.startswith("REJECTED:") for s in at.success)
    assert len([t for t in store.find("paper_trades") if t["approved_by"] == "human"]) == 1
    assert len(store.find("precedents")) == 2 and verify_chain(store).ok
