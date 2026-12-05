"""Dashboard view helpers + headless Streamlit smoke check (SPEC §12, §14 M5 gate, Beats 1 & 2).

Runs fully offline against the SYNTHETIC demo snapshot, rebuilt in `tmp_path`.
"""
from __future__ import annotations

import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from basis import config, dashboard as dash, demo
from basis.config import offline_settings
from basis.ledger.receipts import verify_chain
from basis.ledger.store import JsonlStore
from basis.models import Mode, PayoffLabel, Quote, Route
from basis.routing import reasons as R

HOME = Path(__file__).resolve().parent.parent / "app" / "Home.py"


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Point every runtime path at tmp_path; ignore `.env`."""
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


def by_pair(decisions):
    return {d.pair_id: d for d in decisions}


def test_demo_cycle_guarantees_beats_1_and_2(sandbox):
    store = JsonlStore()
    result = dash.run(dash.DEMO_LABEL, Mode.REPLAY, store)
    assert result.synthetic is True and result.mode == Mode.REPLAY
    d = by_pair(result.decisions)

    auto = d["demo-auto-gulls-owls"]                                   # Beat 2
    assert auto.route == Route.AUTO and auto.reasons == [R.ALL_CHECKS_PASSED] and auto.synthetic is True
    assert auto.rules.model == "mock-llm" and auto.rules.decision_equiv_prob is None
    assert auto.pricing.contracts == D("18") and auto.pricing.net_profit_total > 0
    assert all(f.quote_a.verified and f.quote_b.verified for f in auto.rules.findings)
    assert len(result.trades) == 1 and result.trades[0].decision_id == auto.decision_id

    trap = d["demo-trap-harbor-shutdown"]                              # Beat 1
    assert trap.route == Route.BLOCK and trap.reasons == [R.LABEL_INCOMPARABLE]
    assert trap.rules.label == PayoffLabel.INCOMPARABLE and trap.pricing is None

    sub = d["demo-subset-gulls-margin"]
    assert sub.route == Route.ESCALATE and R.LABEL_SUBSET in sub.reasons
    assert sub.pricing.structure == "subset_safe" and sub.pricing.contracts == D("25")

    assert verify_chain(store).ok
    manifest = json.loads((sandbox / "demo" / demo.DEMO_SNAPSHOT_ID / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["synthetic"] is True
    for path in (sandbox / "verdicts").glob("*.json"):
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["synthetic"] is True and doc["model"] == "mock-llm"

    view = dash.view_from_result(result, store)
    assert dash.provenance(view)[0] == "red" and "SYNTHETIC REPLAY" in dash.provenance(view)[1]
    assert [x.route for x in dash.sort_decisions(view.decisions)] == [Route.AUTO, Route.ESCALATE, Route.BLOCK]

    again = dash.load_last(store)                                      # survives a refresh
    assert again.synthetic and by_pair(again.decisions).keys() == d.keys() and set(again.pairs) == set(d)
    assert dash.receipt_for(store, auto.decision_id)["payload"]["route"] == "AUTO"

    rows = dash.waterfall_rows(auto.pricing)
    assert [r["step"] for r in rows] == ["Gross edge", "Kalshi fee", "Polymarket fee", "Carry", "Net profit"]
    assert rows[0]["amount"] == pytest.approx(0.80) and rows[1]["amount"] == pytest.approx(-0.32)
    assert rows[3]["end"] == pytest.approx(rows[4]["amount"]) == pytest.approx(float(auto.pricing.net_profit_total))

    gaps = dash.top_of_book_rows(view.pairs["demo-trap-harbor-shutdown"])
    assert gaps[1]["apparent gap / contract"] == "-0.9400" and gaps[0]["apparent gap / contract"] == "+0.9100"
    payoff = dash.subset_payoff_rows(sub.rules.label, view.pairs[sub.pair_id])
    assert payoff[0]["top-of-book cost"] == "0.9500" and payoff[1]["worst case"] == "$0"
    assert dash.subset_payoff_rows(auto.rules.label, None) == []

    exposure = {(r["scope"], r["name"]): r["open"] for r in dash.exposure_rows(store)}
    assert exposure[("venue", "kalshi")] + exposure[("venue", "polymarket")] == pytest.approx(17.745)
    assert len(dash.trade_rows(store)) == 1 and dash.trade_rows(store)[0]["synthetic"] is True


def test_real_settings_allowlist_is_not_widened_outside_the_demo(sandbox):
    """The invented series is allowlisted for the synthetic replay only, never in settings."""
    dash.run(dash.DEMO_LABEL, Mode.REPLAY, JsonlStore())
    assert config.get_settings().auto_series_allowlist_set == frozenset()
    assert dash.snapshot_choices(sandbox / "snapshots") == [dash.DEMO_LABEL]


def test_highlight_escapes_html_and_marks_only_verified_quotes():
    text = "[RULES_PRIMARY]\nIf <b>Team A</b> wins   the game, then Yes.\n\n[RULES_SECONDARY]\nSource & more."
    norm = dash.normalize(text)
    start = norm.index("Team A")
    good = Quote(text="x", verified=True, start=start, end=start + len("Team A</b> wins the game"))
    bad = Quote(text="Source & more.", verified=False, start=None, end=None)
    out = dash.highlight_rules(text, [good, bad, None])
    assert "<mark>Team A&lt;/b&gt; wins the game</mark>" in out
    assert "<b>Team A" not in out and "Source &amp; more." in out and out.count("<mark>") == 1
    assert out.startswith("<b>[RULES_PRIMARY]</b>") and "<b>[RULES_SECONDARY]</b>" in out


def test_badges_gate_pill_and_banners():
    from basis.risk.gate import gate_state

    assert dash.decision_badge(None) == "n/a" and dash.decision_badge(0.96) == "96%"
    assert dash.gate_pill(gate_state(12, 0)).startswith("PILOT · 95% UB: 22.1% vs 3% [Illustrative]")
    assert dash.provenance(None)[0] == "gray"
    replay = dash.View("s", Mode.REPLAY, False, captured_at="2026-12-05T17:00:00+00:00")
    assert dash.provenance(replay) == ("amber", "REPLAY — captured 12:00:00 ET")
    assert dash.provenance(dash.View("s", Mode.LIVE, False))[0] == "green"
    curve = dash.cp_curve()
    assert len(curve) == 200 and curve[11]["upper_bound_95"] == pytest.approx(0.220922, abs=1e-6)
    assert curve[97]["upper_bound_95"] > 0.03 > curve[98]["upper_bound_95"]


def test_archive_ledger_moves_files_without_deleting(sandbox):
    store = JsonlStore()
    dash.run(dash.DEMO_LABEL, Mode.REPLAY, store)
    dest = dash.archive_ledger(store)
    assert dest is not None and (dest / "receipts.jsonl").is_file()
    assert store.find("receipts") == [] and dash.load_last(store) is None
    assert dash.archive_ledger(store) is None


def test_streamlit_headless_smoke_beats_1_and_2(sandbox):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(HOME), default_timeout=60).run()
    assert not at.exception
    assert "NO CYCLE YET" in at.markdown[0].value
    assert [t.label for t in at.tabs] == ["Workspace", "Review Queue & Precedents", "Ledger, Autonomy Gate & Eval"]

    at.button(key="run_cycle").click().run()
    assert not at.exception and not at.error
    assert any("AUTO false-equivalence count: 0 | 8/8 cases held" in x.value for x in at.success)
    text = " ".join(m.value for m in at.markdown)
    assert "SYNTHETIC REPLAY" in at.markdown[0].value
    assert ">AUTO</span>" in text and "ALL_CHECKS_PASSED" in text and "<mark>" in text       # Beat 2 (default row)
    assert "contract_terms_pdf: unread" in text
    metrics = {m.label: m.value for m in reversed(at.metric)}   # first occurrence wins (Workspace tab)
    assert metrics["Payoff label"] == "EQUIVALENT_NORMAL" and metrics["Decision-1 Calibrated Equiv Prob"] == "n/a"
    assert any("Chain verified: 4" in s.value for s in at.success)

    at.radio(key="board").set_value(2).run()                                                 # Beat 1
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert ">BLOCK</span>" in text and "LABEL_INCOMPARABLE" in text
    assert "The gap is the price of the rules disagreeing." in text

    at.toggle(key="kill_switch").set_value(True).run()
    assert any("KILL SWITCH ACTIVE" in e.value for e in at.error)
    at.button(key="run_cycle").click().run()
    assert not at.exception
    assert ">BLOCK</span>" in " ".join(m.value for m in at.markdown)
    assert len(JsonlStore().find("paper_trades")) == 1                                       # no new fill
