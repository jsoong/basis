"""M0 scaffold checks: config constants, model serialization, CLI skeleton."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from basis import cli, config
from basis.models import FeeParams, LegQuote, Mode, PayoffLabel, PriceLevel, Route, Side, Venue

ROOT = Path(__file__).resolve().parent.parent


def test_threshold_constants_match_spec():
    assert config.MIN_NET_EDGE == Decimal("0.005")
    assert config.WIDE_GAP == Decimal("0.08")
    assert config.SKEW_MAX_S == 5.0
    assert config.DEPTH_BUFFER == Decimal("0.5")
    assert config.BOOK_MAX_AGE_S == 30.0
    assert config.PILOT_MAX_NOTIONAL == Decimal("25")
    assert config.EVENT_MAX_NOTIONAL == Decimal("50")
    assert config.VENUE_MAX_NOTIONAL == Decimal("150")
    assert config.TIER2_MULT == {
        "high": Decimal("0.5"),
        "medium": Decimal("0.75"),
        "low": Decimal("1.0"),
    }
    assert config.GATE_CONFIDENCE == 0.95
    assert config.GATE_ASSUMED_EDGE == Decimal("0.03")
    assert config.GATE_LOSS == Decimal("0.97")
    assert config.SCALED_MULT == Decimal("4")


def test_offline_settings_defaults(monkeypatch):
    for var in ("BASIS_MODE", "AUTO_SERIES_ALLOWLIST", "KILL_SWITCH", "GEMINI_THINKING_LEVEL",
                "RF_RATE", "KALSHI_APY", "POLY_APY", "TIER2_HIGH_ESCALATES", "GEMINI_MODEL"):
        monkeypatch.delenv(var, raising=False)
    s = config.offline_settings()
    assert s.basis_mode == Mode.REPLAY and s.is_replay
    assert s.gemini_model == "gemini-4-hydrogen"  # SPEC §16
    assert s.thinking_level == "medium"
    assert s.auto_series_allowlist_set == frozenset()  # fail-closed
    assert s.tier2_high_escalates is True
    assert s.kill_switch is False
    assert (s.rf_rate, s.kalshi_apy, s.poly_apy) == (Decimal("0.043"), Decimal("0.035"), Decimal("0.0"))


def test_allowlist_and_thinking_level_parsing():
    s = config.offline_settings(auto_series_allowlist=" kxtest, KXNBAGAME ,,", gemini_thinking_level="minimal")
    assert s.auto_series_allowlist_set == frozenset({"KXTEST", "KXNBAGAME"})
    assert s.thinking_level == "medium"


def test_models_serialize_decimals_as_strings():
    q = LegQuote(
        venue=Venue.KALSHI,
        market_id="KXTEST-1",
        side=Side.YES,
        asks=[PriceLevel(price=Decimal("0.45"), size=Decimal("8"))],
        bids=[],
        fetched_at=datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc),
        mode=Mode.REPLAY,
    )
    d = q.model_dump(mode="json")
    assert d["asks"][0] == {"price": "0.45", "size": "8"}
    assert d["venue"] == "kalshi" and d["synthetic"] is False
    assert LegQuote.model_validate(d) == q
    fee = FeeParams(model="none", rate=Decimal("0"), exponent=0, source="gamma_feeSchedule", verified=False)
    assert fee.model == "none"
    assert {r.value for r in Route} == {"AUTO", "ESCALATE", "BLOCK"}
    assert len(PayoffLabel) == 5


def test_cli_help_and_subcommands(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    for name in ("capture", "cycle", "eval", "regress", "find", "status"):
        assert name in out
    assert cli.main([]) == 0


def test_env_example_has_names_only():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    kv = dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))
    for secret in ("GEMINI_API_KEY", "MONGODB_URI", "LLM_API_KEY", "EMBEDDING_API_KEY", "COGNEE_API_KEY"):
        assert kv[secret] == ""
    assert kv["BASIS_MODE"] == "replay"


def test_no_trading_sdks_declared():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    assert "py-clob-client" not in text and "kalshi-python" not in text
