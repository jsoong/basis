"""Settings (from `.env`) and threshold constants (SPEC §2).

Constants are module-level and immutable by convention; the pure core
(`pricing/`, `risk/`, `routing/`) receives values as arguments and performs no I/O.
"""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from basis.models import Mode

# --- Paths -----------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SEEDS_PATH = DATA_DIR / "seeds" / "pairs.yaml"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
FIXTURES_DIR = DATA_DIR / "fixtures"
REGRESSION_DIR = FIXTURES_DIR / "regression"
SAFETY_DIR = FIXTURES_DIR / "safety"
VERDICTS_DIR = FIXTURES_DIR / "verdicts"
CACHE_DIR = DATA_DIR / "cache"
LEDGER_DIR = DATA_DIR / "ledger"
STATE_DIR = DATA_DIR / "state"
KILL_SWITCH_PATH = STATE_DIR / "kill_switch.json"

# --- Threshold constants (SPEC §2) -----------------------------------------
MIN_NET_EDGE = Decimal("0.005")
WIDE_GAP = Decimal("0.08")
SKEW_MAX_S = 5.0
DEPTH_BUFFER = Decimal("0.5")
BOOK_MAX_AGE_S = 30.0
PILOT_MAX_NOTIONAL = Decimal("25")
EVENT_MAX_NOTIONAL = Decimal("50")
VENUE_MAX_NOTIONAL = Decimal("150")
TIER2_MULT = {"high": Decimal("0.5"), "medium": Decimal("0.75"), "low": Decimal("1.0")}
GATE_CONFIDENCE = 0.95
GATE_ASSUMED_EDGE = Decimal("0.03")
GATE_LOSS = Decimal("0.97")
SCALED_MULT = Decimal("4")

# --- HTTP / venue constants (SPEC §2, §4) -----------------------------------
HTTP_TIMEOUT_S = 10.0
HTTP_RETRY_BACKOFF_S = (0.5, 1.5)
KALSHI_BASE_URL = "https://external-api.kalshi.com/trade-api/v2"
POLY_GAMMA_URL = "https://gamma-api.polymarket.com"
POLY_CLOB_URL = "https://clob.polymarket.com"
KALSHI_FEE_BASE = Decimal("0.07")
MONGO_TIMEOUT_MS = 3000
COGNEE_TIMEOUT_S = 15.0
PROMPT_VERSION = "v1"
# SPEC §16 Decision-1 gate (applied only when the probability is not None)
DECISION_MODEL = "gemini-decision-1"
DECISION_INJECTION_MAX = 0.25  # > this -> injection flag "decision1_injection"
DECISION_EQUIV_MIN = 0.90  # < this on EQUIVALENT_NORMAL -> ESCALATE: LOW_DECISION_CONFIDENCE
VALID_THINKING_LEVELS = ("low", "medium", "high")


class Settings(BaseSettings):
    """Runtime settings. Variable names mirror `.env.example` (case-insensitive)."""

    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    basis_mode: Mode = Mode.REPLAY
    basis_snapshot: str = ""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"  # SPEC §16
    gemini_thinking_level: str = "medium"

    # Kept as a raw comma-separated string; use `.auto_series_allowlist_set`.
    auto_series_allowlist: str = ""
    tier2_high_escalates: bool = True

    mongodb_uri: str = ""
    mongodb_db: str = "basis"

    cognee_enabled: bool = False
    cognee_service_url: str = ""  # with cognee_api_key -> Cognee Cloud via cognee.serve()
    cognee_api_key: str = ""
    llm_provider: str = "gemini"  # local Cognee needs BOTH the LLM and the embedding provider
    llm_model: str = "gemini/gemini-flash-latest"
    llm_api_key: str = ""
    embedding_provider: str = "gemini"
    embedding_model: str = "gemini/gemini-embedding-001"
    embedding_api_key: str = ""

    rf_rate: Decimal = Decimal("0.043")
    kalshi_apy: Decimal = Decimal("0.035")
    poly_apy: Decimal = Decimal("0.0")
    kill_switch: bool = False

    @property
    def auto_series_allowlist_set(self) -> frozenset[str]:
        """Empty allowlist is fail-closed: every AUTO candidate escalates."""
        return frozenset(
            s.strip().upper() for s in self.auto_series_allowlist.split(",") if s.strip()
        )

    @property
    def thinking_level(self) -> str:
        """`minimal` (or anything unknown) is rejected by the model; fall back to medium."""
        lvl = self.gemini_thinking_level.strip().lower()
        return lvl if lvl in VALID_THINKING_LEVELS else "medium"

    @property
    def is_replay(self) -> bool:
        return self.basis_mode == Mode.REPLAY


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def offline_settings(**overrides) -> Settings:
    """Settings that ignore `.env` and the process environment defaults (tests, replay demos)."""
    return Settings(_env_file=None, **overrides)
