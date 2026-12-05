"""Shared SYNTHETIC rules-text fixtures for the rules-checker tests. Not venue data."""
from __future__ import annotations

from decimal import Decimal

from basis.models import FeeParams, Venue, VenueMarket
from basis.rules.canonical import build_rules_text, rules_sha256

SYNTH_PAIR_ID = "synthetic-rules-demo"

KALSHI_PARTS = {
    "title": "Will the Harbor City Gulls beat the Ridgeview Owls on Dec 5, 2026?",
    "yes_sub_title": "Harbor City Gulls",
    "rules_primary": (
        "If the Harbor City Gulls win the Harbor City Gulls vs Ridgeview Owls professional "
        "basketball game originally scheduled for Dec 5, 2026, then the market resolves to Yes."
    ),
    "rules_secondary": (
        "If the game is postponed and not completed within two weeks of the original date, "
        "the market resolves to a fair value determined by the Exchange. Outcomes are verified "
        "using the official league box score."
    ),
}
KALSHI_SOURCES = [{"name": "Example League", "url": "https://www.example-league.test/scores"}]

POLY_PARTS = {
    "title": "Gulls vs. Owls",
    "description": (
        "In the upcoming game, scheduled for December 5, 2026: if the Harbor City Gulls win, "
        "the market will resolve to “Gulls”. If the Ridgeview Owls win, the market will "
        "resolve to “Owls”.\n\nIf the game is postponed, this market will remain open until "
        "the game has been completed. If the game is canceled entirely, with no make-up game, "
        "this market will resolve 50-50. The resolution source is the official league box score."
    ),
    "end_date": "2026-12-05T23:00:00Z",
}


def make_market(
    venue: Venue,
    parts: dict[str, str],
    sources: list[dict] | None = None,
    series_id: str | None = None,
) -> VenueMarket:
    text = build_rules_text(venue, parts, sources)
    return VenueMarket(
        venue=venue,
        market_id="KXSYNTH-26DEC05" if venue == Venue.KALSHI else "synthetic-poly-1",
        series_id=series_id,
        title=parts.get("title", ""),
        status="open",
        rules_parts=parts,
        rules_text=text,
        rules_sha256=rules_sha256(text),
        settlement_sources=sources or [],
        contract_terms_url="https://example.test/terms.pdf" if venue == Venue.KALSHI else None,
        fee=FeeParams(
            model="kalshi_quadratic" if venue == Venue.KALSHI else "poly_quadratic",
            rate=Decimal("0.07") if venue == Venue.KALSHI else Decimal("0.05"),
            source="series" if venue == Venue.KALSHI else "gamma_feeSchedule",
            verified=True,
        ),
    )


def synth_pair(kalshi_extra: str = "", poly_extra: str = "") -> tuple[VenueMarket, VenueMarket]:
    kp, pp = dict(KALSHI_PARTS), dict(POLY_PARTS)
    if kalshi_extra:
        kp["rules_secondary"] += kalshi_extra
    if poly_extra:
        pp["description"] += poly_extra
    return (
        make_market(Venue.KALSHI, kp, KALSHI_SOURCES, series_id="KXTEST"),
        make_market(Venue.POLYMARKET, pp),
    )


QA_EVENT = "If the Harbor City Gulls win the Harbor City Gulls vs Ridgeview Owls professional basketball game"
QB_EVENT = "if the Harbor City Gulls win, the market will resolve to"
QA_SOURCE = "Outcomes are verified using the official league box score."
QB_SOURCE = "The resolution source is the official league box score."
QA_CUTOFF = "originally scheduled for Dec 5, 2026"
QB_CUTOFF = "scheduled for December 5, 2026"
QA_POSTPONE = "the market resolves to a fair value determined by the Exchange"
QB_POSTPONE = "this market will resolve 50-50"


def good_output(**overrides) -> dict:
    """A clean 3x SAME extraction over the synthetic pair (what a correct LLM would return)."""
    out = {
        "findings": [
            {"dimension": "event_definition", "relation": "SAME", "quote_a": QA_EVENT, "quote_b": QB_EVENT, "explanation": "Same winner condition."},
            {"dimension": "resolution_source", "relation": "SAME", "quote_a": QA_SOURCE, "quote_b": QB_SOURCE, "explanation": "Both use the league box score."},
            {"dimension": "cutoff_time", "relation": "SAME", "quote_a": QA_CUTOFF, "quote_b": QB_CUTOFF, "explanation": "Same scheduled game."},
        ],
        "tier2": [
            {"topic": "postponement_cancellation", "differs": True, "severity": "medium", "quote_a": QA_POSTPONE, "quote_b": QB_POSTPONE, "summary": "Fair value vs 50-50 on cancellation."},
            {"topic": "oracle_dispute_governance", "differs": True, "severity": "medium", "quote_a": None, "quote_b": None, "summary": "Exchange governance vs optimistic oracle; not quoted in either text."},
        ],
        "injection_suspected": False,
    }
    out.update(overrides)
    return out
