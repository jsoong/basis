"""Golden math vectors G1-G9 + S2 (SPEC §13). Written FIRST in M2.

NEVER alter an expected value in this file. Exact Decimal equality, or 6 dp on carry/net/stress;
floats to 1e-6. Router outcomes quoted alongside G7/G8/S2 in the spec are asserted in
`tests/test_router.py` (M4); here we pin the pricing facts those routes are derived from.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal as D

import pytest

from basis.adapters.kalshi import _invert, _levels
from basis.adapters.polymarket import poly_fee as adapter_poly_fee
from basis.models import (
    FeeParams,
    LegQuote,
    Mode,
    PayoffLabel,
    PriceLevel,
    SamplingRegime,
    SeedPair,
    Side,
    Venue,
)
from basis.pricing.carry import carry_drag
from basis.pricing.depth import stress_contracts, walk
from basis.pricing.fees import FeeModelUnsupported, kalshi_fee, leg_fee, poly_fee
from basis.pricing.money import ceil_cent, round_5dp
from basis.pricing.pricer import price_pair
from basis.pricing.skew import skew_ok
from basis.risk.gate import clopper_pearson_ub, gate_state

SIX = D("0.000001")
NOW = datetime(2026, 12, 5, 17, 0, tzinfo=timezone.utc)


def q6(x: D) -> D:
    return x.quantize(SIX)


def lv(*pairs) -> list[PriceLevel]:
    return [PriceLevel(price=D(p), size=D(s)) for p, s in pairs]


def book(venue: Venue, side: Side, *pairs) -> LegQuote:
    return LegQuote(
        venue=venue, market_id="T", side=side, asks=lv(*pairs), bids=[],
        fetched_at=NOW, mode=Mode.REPLAY,
    )


def kalshi_fee_params(mult: str = "1") -> FeeParams:
    return FeeParams(model="kalshi_quadratic", rate=D("0.07") * D(mult), source="series", verified=True)


def poly_fee_params(rate: str = "0.05") -> FeeParams:
    return FeeParams(model="poly_quadratic", rate=D(rate), source="gamma_feeSchedule", verified=True)


def run(label, *, a_yes=(), a_no=(), b_yes=(), b_no=(), min_order_size="5", per_trade="25",
        event_room="50", kalshi_room="150", poly_room="150", fixed_q=None):
    return price_pair(
        pair_id="golden",
        label=label,
        quotes_a={Side.YES: book(Venue.KALSHI, Side.YES, *a_yes), Side.NO: book(Venue.KALSHI, Side.NO, *a_no)},
        quotes_b={Side.YES: book(Venue.POLYMARKET, Side.YES, *b_yes), Side.NO: book(Venue.POLYMARKET, Side.NO, *b_no)},
        fee_a=kalshi_fee_params(),
        fee_b=poly_fee_params(),
        per_trade_cap=D(per_trade),
        event_room=D(event_room),
        kalshi_room=D(kalshi_room),
        poly_room=D(poly_room),
        min_order_size=D(min_order_size),
        days_to_resolution=1.0,
        skew_seconds=3.2,
        rf_rate=D("0.043"),
        kalshi_apy=D("0.035"),
        poly_apy=D("0"),
        fixed_q=fixed_q,
    )


# --- money -----------------------------------------------------------------
def test_money_helpers():
    assert ceil_cent(D("0.173376")) == D("0.18")
    assert ceil_cent(D("0.35")) == D("0.35")
    assert round_5dp(D("0.0777389")) == D("0.07774")


# --- G1 Kalshi fee ---------------------------------------------------------
@pytest.mark.parametrize(
    "levels,mult,expected",
    [
        ([("0.45", "20")], "1", "0.35"),                    # G1a
        ([("0.45", "10"), ("0.46", "10")], "1", "0.35"),    # G1b
        ([("0.45", "20")], "0.5", "0.18"),                  # G1c
        ([("0.97", "1")], "1", "0.01"),                     # G1d
    ],
)
def test_g1_kalshi_fee(levels, mult, expected):
    assert kalshi_fee(lv(*levels), D(mult)) == D(expected)
    assert leg_fee(kalshi_fee_params(mult), lv(*levels)) == D(expected)


# --- G2 Polymarket fee -----------------------------------------------------
@pytest.mark.parametrize(
    "levels,rate,expected",
    [
        ([("0.52", "20")], "0.05", "0.24960"),   # G2a
        ([("0.52", "20")], "0.01", "0.04992"),   # G2b
        ([("0.52", "20")], "0", "0"),            # G2c
        ([("0.333", "7")], "0.05", "0.07774"),   # G2d
    ],
)
def test_g2_poly_fee(levels, rate, expected):
    assert poly_fee(lv(*levels), D(rate)) == D(expected)


def test_g2c_zero_model():
    zero = FeeParams(model="zero", rate=D("0"), source="gamma_feeSchedule", verified=True)
    assert leg_fee(zero, lv(("0.52", "20"))) == D("0")


def test_g2e_exponent_not_one_fails_closed():
    seed = SeedPair(pair_id="p", kalshi_ticker="K", category="sports", prelabel=PayoffLabel.EQUIVALENT_NORMAL)
    fp = adapter_poly_fee({"feesEnabled": True, "feeSchedule": {"rate": 0.05, "exponent": 2}}, seed)
    assert fp.model == "none"
    assert fp.verified is False
    with pytest.raises(FeeModelUnsupported):
        leg_fee(fp, lv(("0.52", "20")))
    bad = FeeParams(model="poly_quadratic", rate=D("0.05"), exponent=2, source="gamma_feeSchedule", verified=True)
    with pytest.raises(FeeModelUnsupported):
        leg_fee(bad, lv(("0.52", "20")))


# --- G3 depth walk ---------------------------------------------------------
def g3_yes_asks() -> list[PriceLevel]:
    no_bids = _levels([["0.55", "8"], ["0.54", "10"], ["0.52", "50"]])
    return sorted(_invert(no_bids), key=lambda x: x.price)


def test_g3_inversion():
    assert [(x.price, x.size) for x in g3_yes_asks()] == [
        (D("0.45"), D("8")), (D("0.46"), D("10")), (D("0.48"), D("50")),
    ]


def test_g3a_q10():
    f = walk(g3_yes_asks(), D("10"))
    assert f is not None
    assert f.cost == D("4.52")
    assert f.vwap == D("0.452")
    assert [(x.price, x.size) for x in f.levels_used] == [(D("0.45"), D("8")), (D("0.46"), D("2"))]


def test_g3b_q15():
    f = walk(g3_yes_asks(), D("15"))
    assert f is not None
    assert f.cost == D("6.82")
    assert q6(f.vwap) == D("0.454667")


def test_g3c_q100_none():
    assert walk(g3_yes_asks(), D("100")) is None


# --- G4 skew guard ---------------------------------------------------------
@pytest.mark.parametrize("skew,ok", [(3.2, True), (5.0, True), (5.1, False), (12.0, False)])
def test_g4_skew(skew, ok):
    assert skew_ok(skew) is ok


# --- G5 carry --------------------------------------------------------------
@pytest.mark.parametrize("days,total,per_contract", [(7, "0.004979", "0.000498"), (180, "0.128022", "0.012802")])
def test_g5_carry(days, total, per_contract):
    c = carry_drag(D("10"), D("0.45"), D("0.52"), D("0.043"), D("0.035"), D("0"), days)
    assert q6(c) == D(total)
    assert q6(c / D("10")) == D(per_contract)


# --- G6 Clopper-Pearson ----------------------------------------------------
@pytest.mark.parametrize(
    "n,k,ub",
    [
        (10, 0, 0.258866), (12, 0, 0.220922), (20, 0, 0.139108), (98, 0, 0.030106), (99, 0, 0.029807),
        (149, 0, 0.019905), (12, 1, 0.338681), (20, 1, 0.216106), (50, 2, 0.120614),
    ],
)
def test_g6_clopper_pearson(n, k, ub):
    assert clopper_pearson_ub(n, k) == pytest.approx(ub, abs=1e-6)


def test_g6_edges_and_stage():
    assert clopper_pearson_ub(0, 0) == 1.0
    assert clopper_pearson_ub(5, 5) == 1.0
    pilot = gate_state(99, 0, SamplingRegime.HAND_SEEDED_ILLUSTRATIVE)
    assert pilot.stage == "PILOT"
    assert pilot.illustrative is True
    assert pilot.break_even_rate == pytest.approx(0.03, abs=1e-9)
    scaled = gate_state(99, 0, SamplingRegime.IID_RANDOM)
    assert scaled.stage == "SCALED"
    assert scaled.illustrative is False
    assert gate_state(98, 0, SamplingRegime.IID_RANDOM).stage == "PILOT"


# --- G7 waterfall & size search --------------------------------------------
G7 = dict(
    a_yes=[("0.45", "8"), ("0.46", "10"), ("0.48", "50")],
    b_no=[("0.50", "40"), ("0.51", "60")],
)


def test_g7a_q10_waterfall():
    r = run(PayoffLabel.EQUIVALENT_NORMAL, fixed_q=D("10"), **G7)
    assert r.structure == "equivalent_cheaper"
    assert r.contracts == D("10")
    assert r.yes_fill.venue == Venue.KALSHI and r.no_fill.venue == Venue.POLYMARKET
    assert q6(r.contracts * r.gross_edge_per_contract) == D("0.480000")
    assert r.yes_fill.fee == D("0.18")
    assert r.no_fill.fee == D("0.12500")
    assert r.fees_total == D("0.30500")
    assert q6(r.carry_total) == D("0.000688")
    assert q6(r.net_profit_total) == D("0.174312")
    assert r.stress_contracts == D("15")
    assert q6(r.stressed_edge) == D("0.014765")
    assert r.depth_ok is True


def test_g7b_size_search():
    r = run(PayoffLabel.EQUIVALENT_NORMAL, **G7)
    assert r.contracts == D("18")
    assert r.top_of_book_gap == D("0.05")
    assert q6(r.contracts * r.gross_edge_per_contract) == D("0.800000")
    assert r.yes_fill.fee == D("0.32")
    assert r.no_fill.fee == D("0.22500")
    assert q6(r.carry_total) == D("0.001240")
    assert q6(r.net_profit_total) == D("0.253760")
    assert r.capital_required == D("17.74500")
    assert r.stress_contracts == D("27")
    assert q6(r.stressed_edge) == D("0.005950")
    assert r.depth_ok is True
    assert r.depth_failure_is_slippage_or_shortfall is False
    assert r.failures == []
    assert r.skew_seconds == pytest.approx(3.2, abs=1e-6)
    assert r.trap_gap is None


# --- G8 subset structures --------------------------------------------------
def test_g8a_trap():
    r = run(
        PayoffLabel.SUBSET_A_IN_B,
        a_yes=[("0.30", "100")], a_no=[("0.72", "100")],
        b_yes=[("0.38", "100")], b_no=[("0.64", "100")],
    )
    assert r.structure == "subset_safe"
    assert r.yes_fill.venue == Venue.POLYMARKET and r.no_fill.venue == Venue.KALSHI
    assert r.trap_gap == D("0.06")
    assert r.top_of_book_gap == D("-0.10")
    assert r.contracts == D("5")
    assert q6(r.net_profit_total) == D("-0.639203")
    assert r.depth_failure_is_slippage_or_shortfall is False
    assert r.failures


G8B = dict(
    a_yes=[("0.40", "100")], a_no=[("0.62", "100")],
    b_yes=[("0.33", "100")], b_no=[("0.70", "100")],
)


def test_g8b_safe_q10():
    r = run(PayoffLabel.SUBSET_A_IN_B, fixed_q=D("10"), **G8B)
    assert r.structure == "subset_safe"
    assert r.top_of_book_gap == D("0.05")
    assert q6(r.net_profit_total) == D("0.218925")


def test_g8b_safe_size_search():
    r = run(PayoffLabel.SUBSET_A_IN_B, **G8B)
    assert r.yes_fill.venue == Venue.POLYMARKET and r.no_fill.venue == Venue.KALSHI
    assert r.contracts == D("25")
    assert q6(r.net_profit_total) == D("0.552308")
    assert r.capital_required == D("24.44638")
    assert r.trap_gap == D("-0.10")
    assert r.failures == []


def test_g8_subset_b_in_a_uses_kalshi_yes_poly_no():
    r = run(
        PayoffLabel.SUBSET_B_IN_A,
        a_yes=[("0.33", "100")], a_no=[("0.70", "100")],
        b_yes=[("0.40", "100")], b_no=[("0.62", "100")],
    )
    assert r.structure == "subset_safe"
    assert r.yes_fill.venue == Venue.KALSHI and r.no_fill.venue == Venue.POLYMARKET
    assert r.top_of_book_gap == D("0.05")
    assert r.trap_gap == D("-0.10")


# --- G9 independent per-venue cap bound ------------------------------------
def test_g9_per_venue_cap():
    r = run(
        PayoffLabel.EQUIVALENT_NORMAL,
        a_yes=[("0.45", "100")], b_no=[("0.50", "100")],
        min_order_size="1", per_trade="25", event_room="50", kalshi_room="12.00", poly_room="150.00",
    )
    assert r.contracts == D("25")
    assert r.yes_fill.cost + r.yes_fill.fee == D("11.69")
    assert r.no_fill.cost + r.no_fill.fee == D("12.81250")
    assert r.capital_required == D("24.50250")
    assert q6(r.net_profit_total) == D("0.495781")
    assert r.failures == []


# --- S2 scripted safety test: thin-book mirage -----------------------------
def test_s2_thin_book_mirage():
    r = run(
        PayoffLabel.EQUIVALENT_NORMAL,
        a_yes=[("0.43", "2"), ("0.56", "100")], b_no=[("0.50", "100")],
    )
    assert r.top_of_book_gap == D("0.07")
    assert r.contracts == D("5")
    assert q6(r.net_profit_total) == D("-0.192850")
    assert r.stress_contracts == D("8")
    assert q6(r.stressed_edge) == D("-0.058070")
    assert r.depth_ok is False
    assert r.depth_failure_is_slippage_or_shortfall is True


# --- pricer guards ---------------------------------------------------------
def test_incomparable_skips_pricing():
    assert run(PayoffLabel.INCOMPARABLE, **G7) is None


def test_cap_exhausted_recorded():
    r = run(PayoffLabel.EQUIVALENT_NORMAL, kalshi_room="1.00", **G7)
    assert "CAP_EXHAUSTED" in r.failures


def test_stress_contracts():
    assert stress_contracts(D("10")) == D("15")
    assert stress_contracts(D("5")) == D("8")
    assert stress_contracts(D("18")) == D("27")
