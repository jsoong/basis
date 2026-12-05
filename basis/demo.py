"""SYNTHETIC demo snapshot: the guaranteed replay path for the demo beats (SPEC §12, §14 M5, §15).

Nothing here is venue data. Teams, tickers, rulebooks and books are invented; the snapshot is
written `"synthetic": true` (red `SYNTHETIC REPLAY` banner) and its verdicts are scripted
(`model: "mock-llm"`, `"synthetic": true`), never presented as Gemini output.

Three pairs:
  * `demo-auto-gulls-owls`      equivalent game winner, G7 book   -> AUTO paper trade (Beat 2)
  * `demo-trap-harbor-shutdown` announcement vs snapshot cutoff   -> BLOCK: INCOMPARABLE (Beat 1)
  * `demo-subset-gulls-margin`  win-by-10 vs win, G8b book        -> ESCALATE: LABEL_SUBSET (Beat 3)

It lives under `data/fixtures/demo/` (tracked), never under the human-owned `data/snapshots/`.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from basis.adapters.base import HttpError, HttpResult, request_key
from basis.config import FIXTURES_DIR, KALSHI_BASE_URL, POLY_CLOB_URL, POLY_GAMMA_URL, PROMPT_VERSION, VERDICTS_DIR
from basis.models import Mode, PayoffLabel, SeedPair

DEMO_DIR = FIXTURES_DIR / "demo"
DEMO_SNAPSHOT_ID = "synthetic-demo"
DEMO_SERIES = ("KXSYNTHGAME",)  # allowlisted ONLY while replaying this synthetic snapshot
DEMO_MODEL = "mock-llm"
T0 = datetime(2026, 12, 5, 17, 0, 0, tzinfo=timezone.utc)

K, G, C = KALSHI_BASE_URL, POLY_GAMMA_URL, POLY_CLOB_URL


class _DictClient:
    """In-memory HttpClient over the invented responses below. Marked synthetic."""

    mode = Mode.REPLAY
    synthetic = True

    def __init__(self, routes: dict):
        self.routes = routes

    def get(self, url: str, params: dict | None = None) -> HttpResult:
        key = request_key(url, params)
        if key not in self.routes:
            raise HttpError(404, url, "(not in synthetic demo)")
        return HttpResult(data=self.routes[key], fetched_at=T0)


def _kalshi(ticker, event, series, title, yes_sub, primary, secondary, yes_dollars, no_dollars, sources) -> dict:
    return {
        f"GET {K}/markets/{ticker}": {"market": {
            "ticker": ticker, "event_ticker": event, "title": title, "yes_sub_title": yes_sub,
            "rules_primary": primary, "rules_secondary": secondary, "status": "active",
            "close_time": "2026-12-05T23:00:00Z", "expected_expiration_time": "2026-12-06T02:00:00Z",
        }},
        f"GET {K}/events/{event}": {"event": {"event_ticker": event, "series_ticker": series}},
        f"GET {K}/series/{series}": {"series": {
            "ticker": series, "fee_type": "quadratic", "fee_multiplier": 1, "settlement_sources": sources,
            "contract_terms_url": f"https://example.test/synthetic-terms/{series}.pdf",
        }},
        f"GET {K}/markets/{ticker}/orderbook": {"orderbook_fp": {"yes_dollars": yes_dollars, "no_dollars": no_dollars}},
    }


def _poly(mid, slug, question, description, outcomes, tokens, yes_asks, no_asks, yes_token, no_token,
          source="", end="2026-12-05T20:00:00Z") -> dict:
    def book(asks):
        return {"asks": [{"price": p, "size": s} for p, s in asks], "bids": [],
                "timestamp": str(int(T0.timestamp() * 1000)), "min_order_size": "5", "tick_size": "0.01"}

    return {
        f"GET {G}/markets/{mid}": {
            "id": mid, "conditionId": f"0xsynthetic{mid}", "slug": slug, "question": question,
            "description": description, "resolutionSource": source, "endDate": end, "version": "v1",
            "outcomes": outcomes, "clobTokenIds": tokens, "active": True, "closed": False,
            "feesEnabled": True, "feeSchedule": {"rate": 0.05, "exponent": 1}, "orderMinSize": 5,
            "orderPriceMinTickSize": 0.01, "events": [{"id": int(mid), "slug": slug}],
        },
        f"GET {C}/book?token_id={yes_token}": book(yes_asks),
        f"GET {C}/book?token_id={no_token}": book(no_asks),
    }


LEAGUE = [{"name": "Synthetic Example League", "url": "https://www.example-league.test/scores"}]

# --- Pair 1: equivalent winner market, G7 book ------------------------------------------------
A_K1 = ("If the Harbor City Gulls win the Harbor City Gulls vs Ridgeview Owls professional "
        "basketball game originally scheduled for Dec 5, 2026, then the market resolves to Yes.")
A_K2 = ("If the game is postponed and not completed within two weeks of the original date, the market "
        "resolves to a fair value determined by the Exchange. Outcomes are verified using the official "
        "league box score.")
A_P = ("In the upcoming game, scheduled for December 5, 2026: if the Harbor City Gulls win, the market "
       "will resolve to \"Gulls\". If the Ridgeview Owls win, the market will resolve to \"Owls\".\n\n"
       "If the game is postponed, this market will remain open until the game has been completed. If the "
       "game is canceled entirely, with no make-up game, this market will resolve 50-50. The resolution "
       "source is the official league box score.")

# --- Pair 2: the trap. Same headline, different clock and source ------------------------------
T_K1 = ("If the Harbor City municipal government shutdown has ended, as shown on the Harbor City Office "
        "of Personnel operating status page at 10:00 AM ET on Dec 12, 2026, then the market resolves to Yes.")
T_K2 = ("Only the status shown on the operating status page at the snapshot time is considered. "
        "Announcements, votes or signed bills that are not yet reflected on the page do not count.")
T_P = ("This market will resolve to \"Yes\" if an official announcement that the Harbor City municipal "
       "government shutdown has ended is made by 11:59 PM ET on December 12, 2026. Otherwise, this market "
       "will resolve to \"No\".\n\nThe resolution source will be a consensus of credible reporting.")

# --- Pair 3: subset. Kalshi needs a 10-point margin, Polymarket only a win. G8b book ----------
S_K1 = ("If the Harbor City Gulls win the Harbor City Gulls vs Ridgeview Owls professional basketball "
        "game originally scheduled for Dec 5, 2026 by more than 10 points, then the market resolves to Yes.")
S_K2 = "Outcomes are verified using the official league box score."
S_P = ("In the upcoming game, scheduled for December 5, 2026: if the Harbor City Gulls win by any margin, "
       "the market will resolve to \"Yes\". Otherwise, the market will resolve to \"No\". The resolution "
       "source is the official league box score.")


def demo_routes() -> dict:
    r: dict = {}
    r.update(_kalshi(
        "KXSYNTHGAME-26DEC05-HCG", "KXSYNTHGAME-26DEC05", "KXSYNTHGAME",
        "Will the Harbor City Gulls beat the Ridgeview Owls on Dec 5, 2026?", "Harbor City Gulls", A_K1, A_K2,
        yes_dollars=[["0.4400", "30.00"], ["0.4300", "5.00"]],
        no_dollars=[["0.5500", "8.00"], ["0.5400", "10.00"], ["0.5200", "50.00"]], sources=LEAGUE,
    ))
    r.update(_poly(
        "990001", "synthetic-gulls-vs-owls", "Gulls vs. Owls", A_P, '["Owls", "Gulls"]', '["9900011", "9900012"]',
        yes_asks=[("0.47", "20"), ("0.49", "15"), ("0.52", "60")], no_asks=[("0.50", "40"), ("0.51", "60")],
        yes_token="9900012", no_token="9900011",
    ))
    r.update(_kalshi(
        "KXSYNTHSHUT-26DEC12", "KXSYNTHSHUT-26", "KXSYNTHSHUT",
        "Will the Harbor City government shutdown end by Dec 12, 2026?", "Shutdown ends", T_K1, T_K2,
        yes_dollars=[["0.0300", "200.00"]], no_dollars=[["0.9500", "200.00"]],
        sources=[{"name": "Harbor City Office of Personnel", "url": "https://personnel.harbor-city.test/status"}],
    ))
    r.update(_poly(
        "990002", "synthetic-harbor-city-shutdown", "Harbor City shutdown ends by December 12?", T_P,
        '["Yes", "No"]', '["9900021", "9900022"]',
        yes_asks=[("0.97", "200")], no_asks=[("0.04", "200")], yes_token="9900021", no_token="9900022",
        end="2026-12-13T04:59:00Z",
    ))
    r.update(_kalshi(
        "KXSYNTHMARGIN-26DEC05-HCG10", "KXSYNTHMARGIN-26DEC05", "KXSYNTHMARGIN",
        "Will the Harbor City Gulls beat the Ridgeview Owls by more than 10 points?", "Gulls by 10+", S_K1, S_K2,
        yes_dollars=[["0.3800", "100.00"]], no_dollars=[["0.6000", "100.00"]], sources=LEAGUE,
    ))
    r.update(_poly(
        "990003", "synthetic-gulls-win", "Will the Gulls beat the Owls?", S_P, '["Yes", "No"]',
        '["9900031", "9900032"]', yes_asks=[("0.33", "100")], no_asks=[("0.70", "100")],
        yes_token="9900031", no_token="9900032",
    ))
    return r


def demo_seeds() -> list[SeedPair]:
    note = "SYNTHETIC demo pair (invented teams/rulebooks); not venue data."
    return [
        SeedPair(pair_id="demo-auto-gulls-owls", kalshi_ticker="KXSYNTHGAME-26DEC05-HCG", poly_market_id="990001",
                 category="sports", prelabel=PayoffLabel.EQUIVALENT_NORMAL, prelabel_note=note, poly_yes_outcome="Gulls"),
        SeedPair(pair_id="demo-trap-harbor-shutdown", kalshi_ticker="KXSYNTHSHUT-26DEC12", poly_market_id="990002",
                 category="politics", prelabel=PayoffLabel.INCOMPARABLE, prelabel_note=note),
        SeedPair(pair_id="demo-subset-gulls-margin", kalshi_ticker="KXSYNTHMARGIN-26DEC05-HCG10",
                 poly_market_id="990003", category="politics", prelabel=PayoffLabel.SUBSET_A_IN_B, prelabel_note=note),
    ]


def _f(dim, rel, qa, qb, why) -> dict:
    return {"dimension": dim, "relation": rel, "quote_a": qa, "quote_b": qb, "explanation": why}


SRC_A = "Outcomes are verified using the official league box score."
SRC_B = "source is the official league box score."

DEMO_OUTPUTS: dict[str, dict] = {
    "demo-auto-gulls-owls": {
        "findings": [
            _f("event_definition", "SAME",
               "If the Harbor City Gulls win the Harbor City Gulls vs Ridgeview Owls professional basketball game",
               "if the Harbor City Gulls win, the market will resolve to", "Both pay on a Gulls win."),
            _f("resolution_source", "SAME", SRC_A, SRC_B, "Both use the official league box score."),
            _f("cutoff_time", "SAME", "originally scheduled for Dec 5, 2026", "scheduled for December 5, 2026",
               "Same scheduled game."),
        ],
        "tier2": [
            {"topic": "postponement_cancellation", "differs": True, "severity": "medium",
             "quote_a": "the market resolves to a fair value determined by the Exchange",
             "quote_b": "this market will resolve 50-50",
             "summary": "On cancellation Kalshi pays an Exchange-determined fair value; Polymarket resolves 50-50."},
            {"topic": "oracle_dispute_governance", "differs": True, "severity": "low", "quote_a": None,
             "quote_b": None, "summary": "Exchange determination vs. oracle dispute process; neither text quotes it."},
        ],
        "injection_suspected": False,
    },
    "demo-trap-harbor-shutdown": {
        "findings": [
            _f("event_definition", "DIFFERENT",
               "Announcements, votes or signed bills that are not yet reflected on the page do not count.",
               "if an official announcement that the Harbor City municipal government shutdown has ended is made",
               "Kalshi pays on a status-page snapshot; Polymarket pays on an announcement."),
            _f("resolution_source", "DIFFERENT",
               "as shown on the Harbor City Office of Personnel operating status page",
               "The resolution source will be a consensus of credible reporting.",
               "One named status page vs. a consensus of reporting."),
            _f("cutoff_time", "DIFFERENT", "at 10:00 AM ET on Dec 12, 2026", "by 11:59 PM ET on December 12, 2026",
               "The cutoffs are almost 14 hours apart."),
        ],
        "tier2": [
            {"topic": "oracle_dispute_governance", "differs": True, "severity": "high", "quote_a": None,
             "quote_b": None, "summary": "Different resolvers; an afternoon announcement settles the legs opposite ways."},
        ],
        "injection_suspected": False,
    },
    "demo-subset-gulls-margin": {
        "findings": [
            _f("event_definition", "A_NARROWER", "by more than 10 points, then the market resolves to Yes",
               "if the Harbor City Gulls win by any margin",
               "Kalshi needs a 10+ point win; Polymarket pays on any win, so Kalshi Yes implies Polymarket Yes."),
            _f("resolution_source", "SAME", SRC_A, SRC_B, "Both use the official league box score."),
            _f("cutoff_time", "SAME", "originally scheduled for Dec 5, 2026", "scheduled for December 5, 2026",
               "Same scheduled game."),
        ],
        "tier2": [
            {"topic": "postponement_cancellation", "differs": False, "severity": "low", "quote_a": None,
             "quote_b": None, "summary": "Neither text addresses postponement."},
        ],
        "injection_suspected": False,
    },
}


def is_demo_snapshot(snapshot_id: str | None) -> bool:
    return snapshot_id == DEMO_SNAPSHOT_ID


def ensure_demo_snapshot(demo_dir: Path | None = None, verdicts_dir: Path | None = None) -> Path:
    """Write the synthetic snapshot and its scripted verdict fixtures if they are missing."""
    from basis.adapters.replay import load_snapshot
    from basis.adapters.snapshot import capture
    from basis.rules.llm import VerdictCache
    from basis.rules.prompt import LLMRulesOutput

    root = Path(demo_dir) if demo_dir else DEMO_DIR
    if not (root / DEMO_SNAPSHOT_ID / "manifest.json").is_file():
        capture(demo_seeds(), _DictClient(demo_routes()), snapshots_dir=root, snapshot_id=DEMO_SNAPSHOT_ID)
    snap = load_snapshot(DEMO_SNAPSHOT_ID, root)
    fixtures = VerdictCache(cache_dir=Path(verdicts_dir) if verdicts_dir else VERDICTS_DIR, use_fixtures=False)
    for seed in snap.seeds:
        pair = snap.pair(seed)
        key = (seed.pair_id, pair.market_a.rules_sha256, pair.market_b.rules_sha256, DEMO_MODEL, PROMPT_VERSION)
        if fixtures.get(*key) is None:
            fixtures.put(*key, LLMRulesOutput.model_validate(DEMO_OUTPUTS[seed.pair_id]), synthetic=True)
    return root / DEMO_SNAPSHOT_ID
