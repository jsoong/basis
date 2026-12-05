"""Pipeline cycle over a SYNTHETIC snapshot (SPEC §1, §10). Regression cases are added in M7.

The snapshot is built in `tmp_path` from the hand-written adapter fixtures (not venue data) and is
written `synthetic: true`.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from basis import cli, config
from basis.adapters.snapshot import capture
from basis.config import KALSHI_BASE_URL as K
from basis.config import offline_settings
from basis.ledger.receipts import verify_chain
from basis.ledger.store import JsonlStore
from basis.models import Mode, PayoffLabel, Route
from basis.pipeline import kill_switch_active, run_cycle, set_kill_switch
from basis.routing import reasons as R
from basis.rules.llm import MockLLM, VerdictCache
from tests.test_adapters_replay import FakeClient, routes, seed

SID = "20261205-170000"
QA = "If Team A wins the game, then the market resolves to Yes."
QB = "This market resolves to the team that wins the game."


def llm_output(**over) -> dict:
    out = {
        "findings": [
            {"dimension": d, "relation": "SAME", "quote_a": QA, "quote_b": QB, "explanation": "synthetic"}
            for d in ("event_definition", "resolution_source", "cutoff_time")
        ],
        "tier2": [
            {"topic": "postponement_cancellation", "differs": False, "severity": "low",
             "quote_a": None, "quote_b": None, "summary": "Neither text addresses postponement."},
        ],
        "injection_suspected": False,
    }
    out.update(over)
    return out


@pytest.fixture
def env(tmp_path):
    fc = FakeClient(routes())
    fc.synthetic = True  # hand-written fixtures: must never be presented as real venue data
    seeds = [seed(), seed(pair_id="p2-missing", kalshi_ticker="KXNOPE")]
    capture(seeds, fc, snapshots_dir=tmp_path / "snaps", snapshot_id=SID)

    class Env:
        snaps = tmp_path / "snaps"
        ledger = tmp_path / "ledger"
        store = JsonlStore(tmp_path / "ledger")
        settings = offline_settings(auto_series_allowlist="KXTEST")

        def cache(self):
            return VerdictCache(cache_dir=tmp_path / "cache", fixtures_dir=tmp_path / "fx")

        def cycle(self, outputs=None, **kw):
            kw.setdefault("settings", self.settings)
            settings = kw.pop("settings")
            kw.setdefault("kill_switch", False)
            llm = MockLLM(outputs if outputs is not None else [llm_output()])
            return run_cycle(settings, snapshots_dir=self.snaps, store=self.store, llm=llm,
                             cache=kw.pop("cache", None) or self.cache(), **kw)

    return Env()


def by_pair(result):
    return {d.pair_id: d for d in result.decisions}


def test_cycle_auto_fills_paper_trade_and_writes_verified_chain(env):
    result = env.cycle()
    assert result.mode == Mode.REPLAY and result.synthetic is True and result.backend == "JSONL"
    d = by_pair(result)
    auto, missing = d["p1"], d["p2-missing"]

    assert auto.route == Route.AUTO and auto.reasons == [R.ALL_CHECKS_PASSED]
    assert auto.rules.label == PayoffLabel.EQUIVALENT_NORMAL and auto.synthetic is True
    assert auto.event_id and auto.snapshot_id == SID
    p = auto.pricing
    assert p.structure == "equivalent_cheaper" and p.contracts == D("18")       # the G7 book
    assert p.yes_fill.fee == D("0.32") and p.no_fill.fee == D("0.22500")
    assert p.capital_required == D("17.74500") and p.net_profit_total > 0
    assert auto.caps_applied["per_trade_cap"] == "25" and auto.gate.stage == "PILOT"

    assert missing.route == Route.BLOCK and missing.reasons == [R.DATA_MISSING] and missing.pricing is None

    assert len(result.trades) == 1 and result.trades[0].decision_id == auto.decision_id
    trades = env.store.find("paper_trades")
    assert len(trades) == 1 and trades[0]["synthetic"] is True and trades[0]["approved_by"] == "auto"
    kinds = [r["kind"] for r in env.store.find("receipts")]
    assert kinds == ["decision", "paper_trade", "decision"]
    assert result.chain.ok and result.chain.length == 3 and verify_chain(env.store).ok
    snaps = env.store.find("snapshots")
    assert len(snaps) == 1 and snaps[0]["snapshot_id"] == SID and snaps[0]["synthetic"] is True
    assert env.store.find("review_queue") == []


def test_open_notional_shrinks_event_room_on_later_cycles(env):
    cache = env.cache()
    first = by_pair(env.cycle(cache=cache))["p1"]
    second = by_pair(env.cycle([], cache=cache))["p1"]          # verdict served from the cache
    assert second.route == Route.AUTO and second.rules.llm_output_sha256 == first.rules.llm_output_sha256
    assert D(second.caps_applied["open_event_notional"]) == D("17.74500")
    third = by_pair(env.cycle([], cache=cache))["p1"]           # 50 - 35.49 = 14.51 of event room left
    assert D(third.caps_applied["event_room"]) == D("50") - 2 * D("17.74500")
    assert third.pricing.capital_required <= D(third.caps_applied["event_room"])
    assert third.pricing.contracts < D("18")
    assert verify_chain(env.store).ok


def test_unallowlisted_series_escalates_into_review_queue(env):
    result = env.cycle(settings=offline_settings())               # empty allowlist: fail closed
    d = by_pair(result)["p1"]
    assert d.route == Route.ESCALATE and d.reasons == [R.SERIES_NOT_ALLOWLISTED]
    assert result.trades == [] and env.store.find("paper_trades") == []
    queue = env.store.find("review_queue")
    assert len(queue) == 1 and queue[0]["decision_id"] == d.decision_id
    assert queue[0]["status"] == "PENDING" and queue[0]["can_approve_trade"] is True


def test_kill_switch_blocks_everything(env, tmp_path):
    result = env.cycle(kill_switch=True, pair_id="p1")
    assert [(d.route, d.reasons) for d in result.decisions] == [(Route.BLOCK, [R.KILL_SWITCH])]
    assert result.trades == [] and result.chain.ok

    path = tmp_path / "state" / "kill_switch.json"
    assert not kill_switch_active(offline_settings(), path)
    assert kill_switch_active(offline_settings(kill_switch=True), path)
    set_kill_switch(True, path)
    assert kill_switch_active(offline_settings(), path)
    set_kill_switch(False, path)
    assert not kill_switch_active(offline_settings(), path)
    path.write_text("not json", encoding="utf-8")
    assert kill_switch_active(offline_settings(), path)            # unreadable -> active


def test_rule_level_blocks_skip_pricing(env):
    d = by_pair(env.cycle([llm_output(injection_suspected=True)]))["p1"]
    assert d.route == Route.BLOCK and d.reasons == [R.INJECTION_BLOCKED] and d.pricing is None
    assert env.store.find("paper_trades") == []


def test_cli_cycle_writes_verified_chain_offline(env, monkeypatch, capsys):
    """`cli cycle` in replay with no LLM and no cached verdict: fails closed, chain still verifies."""
    monkeypatch.setattr(config, "get_settings", lambda: offline_settings(auto_series_allowlist="KXTEST"))
    monkeypatch.setattr(config, "KILL_SWITCH_PATH", env.ledger / "no_kill_switch.json")
    monkeypatch.setattr("basis.rules.llm.CACHE_VERDICTS_DIR", env.ledger / "no_cache")
    rc = cli.main(["cycle", "--snapshots-dir", str(env.snaps), "--snapshot", SID, "--ledger-dir", str(env.ledger)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "SYNTHETIC REPLAY" in out and "Chain verified: 2" in out
    assert "BLOCK    p1: LLM_ERROR" in out and "BLOCK    p2-missing: DATA_MISSING" in out
    assert verify_chain(JsonlStore(env.ledger)).length == 2

    rc = cli.main(["cycle", "--snapshots-dir", str(env.ledger / "empty"), "--ledger-dir", str(env.ledger)])
    assert rc == 2 and "no snapshots" in capsys.readouterr().err
