"""Adapter + snapshot/replay tests. Fully offline: every response below is a hand-written
fixture (synthetic, not live market data) served through a fake HttpClient."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from basis.adapters.base import (
    DataMissing,
    HttpError,
    HttpResult,
    HttpxClient,
    fetch_pair,
    get_pair_quotes,
    parse_dt,
    request_key,
)
from basis.adapters.kalshi import KalshiAdapter
from basis.adapters.polymarket import PolymarketAdapter, poly_fee, token_ids
from basis.adapters.replay import list_snapshots, load_snapshot
from basis.adapters.snapshot import capture, load_seeds
from basis.config import KALSHI_BASE_URL as K
from basis.config import POLY_CLOB_URL as C
from basis.config import POLY_GAMMA_URL as G
from basis.models import Mode, PayoffLabel, SeedPair, Side, Venue
from basis.rules.canonical import rules_sha256

D = Decimal
T0 = datetime(2026, 12, 5, 17, 0, 0, tzinfo=timezone.utc)
TS_MS = int(T0.timestamp() * 1000)


class FakeClient:
    """Dict-backed HttpClient. A value may be a list (served in order, last repeats) or an HttpError."""

    def __init__(self, routes: dict, mode: Mode = Mode.LIVE, now: datetime = T0):
        self.routes = routes
        self.mode = mode
        self.synthetic = False
        self.now = now
        self.calls: list[str] = []

    def get(self, url, params=None) -> HttpResult:
        key = request_key(url, params)
        self.calls.append(key)
        if key not in self.routes:
            raise HttpError(404, url)
        val = self.routes[key]
        if isinstance(val, list):
            n = sum(1 for c in self.calls if c == key)
            val = val[min(n, len(val)) - 1]
        if isinstance(val, HttpError):
            raise val
        if isinstance(val, tuple):  # (data, fetched_at)
            return HttpResult(data=val[0], fetched_at=val[1])
        return HttpResult(data=val, fetched_at=self.now)


def kalshi_market(ticker="KXTEST-26DEC05-A", event="KXTEST-26DEC05", **over):
    m = {
        "ticker": ticker,
        "event_ticker": event,
        "title": "Will Team A win the championship game?",
        "subtitle": "",
        "yes_sub_title": "Team A",
        "no_sub_title": "DEPRECATED DO NOT READ",
        "rules_primary": "If Team A wins the game, then the market resolves to Yes.",
        "rules_secondary": "",
        "early_close_condition": "This market will close early if the game ends.",
        "status": "active",
        "close_time": "2026-12-06T04:00:00Z",
        "expected_expiration_time": "2026-12-06T05:00:00Z",
        "latest_expiration_time": "2026-12-20T05:00:00Z",
        "expiration_time": "1999-01-01T00:00:00Z",  # removed field: must never be read
        "yes_bid": 55,  # retired integer-cent field: must never be read
    }
    m.update(over)
    return {"market": m}


SERIES = {
    "series": {
        "ticker": "KXTEST",
        "fee_type": "quadratic",
        "fee_multiplier": 1,
        "settlement_sources": [{"name": "ESPN", "url": "https://www.espn.com"}],
        "contract_terms_url": "https://kalshi.example/terms/KXTEST.pdf",
    }
}
BOOK_K = {"orderbook_fp": {"yes_dollars": [["0.4400", "30.00"], ["0.4300", "5.00"]],
                           "no_dollars": [["0.5200", "50.00"], ["0.5500", "8.00"], ["0.5400", "10.00"]]}}


def poly_market(**over):
    m = {
        "id": "900001",
        "conditionId": "0xabc",
        "slug": "team-a-vs-team-b",
        "question": "Team A vs. Team B",
        "description": "This market resolves to the team that wins the game.",
        "resolutionSource": "https://www.espn.com",
        "endDate": "2026-12-06T01:00:00Z",
        "version": "v1",
        "outcomes": '["Team B", "Team A"]',
        "clobTokenIds": '["111", "222"]',
        "active": True,
        "closed": False,
        "feesEnabled": True,
        "feeSchedule": {"rate": 0.05, "exponent": 1},
        "orderMinSize": 5,
        "orderPriceMinTickSize": 0.01,
        "events": [{"id": 4242, "slug": "cfb-team-a-team-b", "description": "event description"}],
    }
    m.update(over)
    return m


def book_p(asks, bids, ts=TS_MS, mos="5"):
    return {"asks": [{"price": p, "size": s} for p, s in asks], "bids": [{"price": p, "size": s} for p, s in bids],
            "timestamp": str(ts), "min_order_size": mos, "tick_size": "0.01"}


def routes(**over):
    r = {
        f"GET {K}/markets/KXTEST-26DEC05-A": kalshi_market(),
        f"GET {K}/events/KXTEST-26DEC05": {"event": {"event_ticker": "KXTEST-26DEC05", "series_ticker": "KXTEST"}},
        f"GET {K}/series/KXTEST": SERIES,
        f"GET {K}/markets/KXTEST-26DEC05-A/orderbook": BOOK_K,
        f"GET {G}/markets/900001": poly_market(),
        # Team A is outcome index 1 -> YES token "222", NO token "111". Books deliberately unsorted.
        f"GET {C}/book?token_id=222": book_p([("0.52", "60"), ("0.47", "20"), ("0.49", "15")], [("0.40", "5"), ("0.45", "9")]),
        f"GET {C}/book?token_id=111": book_p([("0.51", "60"), ("0.50", "40")], [("0.48", "7"), ("0.49", "3")]),
    }
    r.update(over)
    return r


def seed(**over):
    base = dict(pair_id="p1", kalshi_ticker="KXTEST-26DEC05-A", poly_market_id="900001", category="sports",
                prelabel=PayoffLabel.EQUIVALENT_NORMAL, poly_yes_outcome="team a")
    base.update(over)
    return SeedPair(**base)


# --- Kalshi --------------------------------------------------------------------
def test_kalshi_market_events_to_series_chain():
    fc = FakeClient(routes())
    m = KalshiAdapter(fc).get_market(seed())
    assert (m.venue, m.market_id, m.event_id, m.series_id) == (Venue.KALSHI, "KXTEST-26DEC05-A", "KXTEST-26DEC05", "KXTEST")
    assert fc.calls == [f"GET {K}/markets/KXTEST-26DEC05-A", f"GET {K}/events/KXTEST-26DEC05", f"GET {K}/series/KXTEST"]
    assert m.fee.model == "kalshi_quadratic" and m.fee.rate == D("0.07") and m.fee.verified and m.fee.source == "series"
    assert m.status == "active"
    assert m.contract_terms_url == "https://kalshi.example/terms/KXTEST.pdf"
    assert m.settlement_sources == [{"name": "ESPN", "url": "https://www.espn.com"}]
    assert m.close_time == datetime(2026, 12, 6, 4, tzinfo=timezone.utc)
    assert m.expected_resolution_time == datetime(2026, 12, 6, 5, tzinfo=timezone.utc)


def test_kalshi_rules_parts_omit_empty_and_skip_no_sub_title():
    m = KalshiAdapter(FakeClient(routes())).get_market(seed())
    assert set(m.rules_parts) == {"title", "yes_sub_title", "rules_primary", "early_close_condition"}
    assert "DEPRECATED" not in m.rules_text
    assert "[TITLE]\nWill Team A win the championship game?" in m.rules_text
    assert "[SUBTITLE]" not in m.rules_text and "[RULES_SECONDARY]" not in m.rules_text
    assert m.rules_text.endswith("[SETTLEMENT_SOURCES]\nESPN - https://www.espn.com")
    assert m.rules_sha256 == rules_sha256(m.rules_text) and len(m.rules_sha256) == 64


def test_kalshi_never_reads_expiration_time_and_falls_back():
    r = routes()
    r[f"GET {K}/markets/KXTEST-26DEC05-A"] = kalshi_market(expected_expiration_time=None)
    m = KalshiAdapter(FakeClient(r)).get_market(seed())
    assert m.expected_resolution_time == datetime(2026, 12, 20, 5, tzinfo=timezone.utc)
    r[f"GET {K}/markets/KXTEST-26DEC05-A"] = kalshi_market(expected_expiration_time=None, latest_expiration_time=None)
    m = KalshiAdapter(FakeClient(r)).get_market(seed())
    assert m.expected_resolution_time == m.close_time


def test_kalshi_event_and_series_are_cached():
    r = routes()
    r[f"GET {K}/markets/KXTEST-26DEC05-B"] = kalshi_market(ticker="KXTEST-26DEC05-B")
    fc = FakeClient(r)
    ad = KalshiAdapter(fc)
    ad.get_market(seed())
    ad.get_market(seed(kalshi_ticker="KXTEST-26DEC05-B"))
    assert fc.calls.count(f"GET {K}/events/KXTEST-26DEC05") == 1
    assert fc.calls.count(f"GET {K}/series/KXTEST") == 1


def test_kalshi_invalid_ticker_with_200_empty_book_is_data_missing():
    # Kalshi's /orderbook answers 200 with empty arrays for a ticker that does not exist.
    r = routes()
    r[f"GET {K}/markets/KXNOPE/orderbook"] = {"orderbook_fp": {"yes_dollars": [], "no_dollars": []}}
    fc = FakeClient(r)
    ad = KalshiAdapter(fc)
    with pytest.raises(DataMissing):
        fetch_pair(seed(kalshi_ticker="KXNOPE"), ad, PolymarketAdapter(fc))
    assert f"GET {K}/markets/KXNOPE/orderbook" not in fc.calls  # existence is validated first
    r[f"GET {K}/markets/KXNOPE"] = {"market": {}}
    with pytest.raises(DataMissing) as ei:
        KalshiAdapter(FakeClient(r)).get_market(seed(kalshi_ticker="KXNOPE"))
    assert ei.value.code == "DATA_MISSING"


def test_kalshi_bid_to_ask_inversion_sorted():
    fc = FakeClient(routes())
    ad = KalshiAdapter(fc)
    q = ad.get_quotes(ad.get_market(seed()))
    yes, no = q[Side.YES], q[Side.NO]
    # G3 book: no_dollars 0.55x8, 0.54x10, 0.52x50 -> YES asks 0.45x8, 0.46x10, 0.48x50
    assert [(lv.price, lv.size) for lv in yes.asks] == [(D("0.45"), D("8")), (D("0.46"), D("10")), (D("0.48"), D("50"))]
    assert [(lv.price, lv.size) for lv in yes.bids] == [(D("0.44"), D("30")), (D("0.43"), D("5"))]
    assert [(lv.price, lv.size) for lv in no.asks] == [(D("0.56"), D("30")), (D("0.57"), D("5"))]
    assert [lv.price for lv in no.bids] == [D("0.55"), D("0.54"), D("0.52")]
    assert yes.venue_ts is None and yes.fetched_at == T0 and yes.mode == Mode.LIVE and not yes.synthetic


def test_kalshi_null_book_arrays_give_empty_quotes():
    r = routes()
    r[f"GET {K}/markets/KXTEST-26DEC05-A/orderbook"] = {"orderbook_fp": {"yes_dollars": None, "no_dollars": None}}
    ad = KalshiAdapter(FakeClient(r))
    q = ad.get_quotes(ad.get_market(seed()))
    assert q[Side.YES].asks == [] and q[Side.NO].asks == [] and q[Side.YES].bids == []


@pytest.mark.parametrize(
    "fee_type,mult,model,rate,verified",
    [
        ("quadratic", 1, "kalshi_quadratic", "0.07", True),
        ("quadratic_with_maker_fees", 0.5, "kalshi_quadratic", "0.035", True),
        ("flat", 1, "none", "0", False),
        (None, None, "none", "0", False),
    ],
)
def test_kalshi_fees(fee_type, mult, model, rate, verified):
    r = routes()
    r[f"GET {K}/series/KXTEST"] = {"series": {"fee_type": fee_type, "fee_multiplier": mult}}
    fee = KalshiAdapter(FakeClient(r)).get_market(seed()).fee
    assert (fee.model, fee.rate, fee.verified, fee.source) == (model, D(rate), verified, "series")


# --- Polymarket ----------------------------------------------------------------
def test_poly_v1_json_string_tokens_and_yes_outcome_case_insensitive():
    m = PolymarketAdapter(FakeClient(routes())).get_market(seed())
    assert (m.yes_token_id, m.no_token_id, m.protocol_version) == ("222", "111", "v1")
    assert (m.market_id, m.event_id, m.status) == ("900001", "4242", "active")
    assert m.min_order_size == D("5") and m.tick_size == D("0.01")
    assert m.rules_parts == {
        "title": "Team A vs. Team B",
        "description": "This market resolves to the team that wins the game.",
        "resolution_source": "https://www.espn.com",
        "end_date": "2026-12-06T01:00:00Z",
    }
    assert m.rules_sha256 == rules_sha256(m.rules_text)


def test_poly_v2_uses_position_ids_native_list():
    pm = poly_market(version="v2", positionIds=["901", "902"], outcomes=["Yes", "No"], clobTokenIds='["bad1", "bad2"]')
    assert token_ids(pm, "YES") == ("901", "902")
    assert token_ids(pm, "no") == ("902", "901")
    # v1 never reads positionIds, even when present
    assert token_ids(poly_market(positionIds=["901", "902"]), "Team B") == ("111", "222")


@pytest.mark.parametrize(
    "over",
    [
        {"version": None},
        {"version": "v3"},
        {"version": 2},
        {"version": "v2"},  # v2 without positionIds
        {"outcomes": '["A", "B", "C"]'},
        {"outcomes": "not json"},
        {"clobTokenIds": '["111"]'},
    ],
)
def test_poly_bad_version_or_tokens_is_data_missing(over):
    with pytest.raises(DataMissing):
        token_ids(poly_market(**over), "Team A")


def test_poly_unmatched_yes_outcome_is_data_missing():
    with pytest.raises(DataMissing):
        PolymarketAdapter(FakeClient(routes())).get_market(seed(poly_yes_outcome="Yes"))


def test_poly_slug_fetch_and_missing_market():
    r = routes()
    r[f"GET {G}/markets/slug/team-a-vs-team-b"] = poly_market()
    ad = PolymarketAdapter(FakeClient(r))
    assert ad.get_market(seed(poly_market_id=None, poly_slug="team-a-vs-team-b")).market_id == "900001"
    with pytest.raises(DataMissing):
        ad.get_market(seed(poly_market_id="nope"))
    with pytest.raises(DataMissing):
        ad.get_market(seed(poly_market_id=None, poly_slug=None))


def test_poly_unsorted_books_are_sorted_and_timestamp_parsed():
    ad = PolymarketAdapter(FakeClient(routes()))
    m = ad.get_market(seed())
    q = ad.get_quotes(m)
    assert [lv.price for lv in q[Side.YES].asks] == [D("0.47"), D("0.49"), D("0.52")]
    assert [lv.price for lv in q[Side.YES].bids] == [D("0.45"), D("0.40")]
    assert [(lv.price, lv.size) for lv in q[Side.NO].asks] == [(D("0.50"), D("40")), (D("0.51"), D("60"))]
    assert [lv.price for lv in q[Side.NO].bids] == [D("0.49"), D("0.48")]
    assert q[Side.YES].venue_ts == T0 and q[Side.NO].venue_ts == T0
    assert m.min_order_size == D("5") and m.tick_size == D("0.01")


def test_parse_dt_epoch_ms_seconds_and_iso():
    assert parse_dt(str(TS_MS)) == T0
    assert parse_dt(TS_MS // 1000) == T0
    assert parse_dt("2026-12-05T17:00:00Z") == T0
    assert parse_dt("2026-12-05T12:00:00-05:00") == T0
    assert parse_dt(None) is None and parse_dt("garbage") is None


def test_poly_fees_all_branches():
    s = seed()
    f = poly_fee(poly_market(feesEnabled=False), s)
    assert (f.model, f.rate, f.source, f.verified) == ("zero", D("0"), "gamma_feeSchedule", True)
    f = poly_fee(poly_market(), s)
    assert (f.model, f.rate, f.exponent, f.source, f.verified) == ("poly_quadratic", D("0.05"), 1, "gamma_feeSchedule", True)
    f = poly_fee(poly_market(feeSchedule={"rate": 0.05, "exponent": 2}), s)  # G2e: fail closed
    assert (f.model, f.rate, f.exponent, f.verified) == ("none", D("0"), 0, False)
    f = poly_fee(poly_market(feeSchedule=None, feesEnabled=None), seed(poly_fee_rate_override=D("0.02")))
    assert (f.model, f.rate, f.source, f.verified) == ("poly_quadratic", D("0.02"), "seed_override", False)
    for cat, rate, model in [("sports", "0.05", "poly_quadratic"), ("weather", "0.01", "poly_quadratic"),
                             ("geopolitics", "0.00", "zero"), ("unknown-cat", "0.05", "poly_quadratic")]:
        f = poly_fee(poly_market(feeSchedule={"rate": None}, feesEnabled=True), seed(category=cat))
        assert (f.model, f.rate, f.source, f.verified) == (model, D(rate), "category_table", False)


def test_poly_sports_end_date_plus_one_day_for_carry():
    ad = PolymarketAdapter(FakeClient(routes()))
    end = datetime(2026, 12, 6, 1, tzinfo=timezone.utc)
    sports = ad.get_market(seed())
    assert sports.close_time == end and sports.expected_resolution_time == end + timedelta(days=1)
    assert ad.get_market(seed(category="econ")).expected_resolution_time == end


def test_poly_status_and_event_description_fallback():
    ad = PolymarketAdapter(FakeClient({}))
    m = ad.parse_market(poly_market(closed=True, description=""), seed())
    assert m.status == "closed" and m.rules_parts["description"] == "event description"
    assert ad.parse_market(poly_market(active=False), seed()).status == "inactive"


# --- Shared HTTP client ----------------------------------------------------------
def _httpx(statuses):
    seen, sleeps = [], []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(statuses[len(seen) - 1], json={"ok": len(seen)})

    client = HttpxClient(httpx.Client(transport=httpx.MockTransport(handler)), sleep=sleeps.append)
    return client, seen, sleeps


def test_http_client_retries_twice_on_429_and_5xx():
    client, seen, sleeps = _httpx([429, 503, 200])
    res = client.get("https://venue.example/x", {"a": 1})
    assert res.data == {"ok": 3} and sleeps == [0.5, 1.5] and res.fetched_at.tzinfo is not None
    assert seen[0] == "https://venue.example/x?a=1"
    client, seen, sleeps = _httpx([500, 500, 500, 200])
    with pytest.raises(HttpError) as ei:
        client.get("https://venue.example/x")
    assert ei.value.status == 500 and len(seen) == 3


def test_http_client_does_not_retry_404():
    client, seen, sleeps = _httpx([404, 200])
    with pytest.raises(HttpError) as ei:
        client.get("https://venue.example/x")
    assert ei.value.status == 404 and len(seen) == 1 and sleeps == []


# --- Pair quotes + skew ------------------------------------------------------------
def _pair(fc):
    k, p = KalshiAdapter(fc), PolymarketAdapter(fc)
    s = seed()
    return k, p, k.get_market(s), p.get_market(s)


def test_pair_quotes_skew_within_limit_no_refetch():
    fc = FakeClient(routes(**{f"GET {K}/markets/KXTEST-26DEC05-A/orderbook": (BOOK_K, T0 + timedelta(seconds=3.2))}))
    k, p, ma, mb = _pair(fc)
    pq = get_pair_quotes(k, p, ma, mb)
    assert pq.skew_seconds == pytest.approx(3.2) and not pq.refetched
    assert fc.calls.count(f"GET {K}/markets/KXTEST-26DEC05-A/orderbook") == 1


def test_pair_quotes_live_refetches_once_when_skew_too_large():
    stale = (BOOK_K, T0 + timedelta(seconds=12))
    fresh = (BOOK_K, T0 + timedelta(seconds=1))
    fc = FakeClient(routes(**{f"GET {K}/markets/KXTEST-26DEC05-A/orderbook": [stale, fresh]}))
    pq = get_pair_quotes(*_pair(fc))
    assert pq.refetched and pq.skew_seconds == pytest.approx(1.0)
    # still skewed after the single refetch -> passed through for the router (BLOCK: SKEW_TOO_LARGE)
    fc = FakeClient(routes(**{f"GET {K}/markets/KXTEST-26DEC05-A/orderbook": stale}))
    pq = get_pair_quotes(*_pair(fc))
    assert pq.refetched and pq.skew_seconds == pytest.approx(12.0)
    assert fc.calls.count(f"GET {K}/markets/KXTEST-26DEC05-A/orderbook") == 2


def test_skew_ignores_polymarket_last_change_timestamp():
    # A quiet Polymarket book carries a day-old `timestamp`; that is not cross-venue skew.
    old = TS_MS - 86_400_000
    r = routes()
    r[f"GET {C}/book?token_id=222"] = book_p([("0.47", "20")], [], ts=old)
    r[f"GET {C}/book?token_id=111"] = book_p([("0.50", "40")], [], ts=old)
    pq = get_pair_quotes(*_pair(FakeClient(r)))
    assert pq.skew_seconds == 0.0 and not pq.refetched
    assert pq.quotes_b[Side.YES].venue_ts == T0 - timedelta(days=1)


def test_pair_quotes_replay_never_refetches():
    stale = (BOOK_K, T0 + timedelta(seconds=12))
    fc = FakeClient(routes(**{f"GET {K}/markets/KXTEST-26DEC05-A/orderbook": stale}), mode=Mode.REPLAY)
    pq = get_pair_quotes(*_pair(fc))
    assert not pq.refetched and pq.skew_seconds == pytest.approx(12.0)


# --- Snapshot capture + replay --------------------------------------------------------
def test_capture_then_replay_round_trip(tmp_path):
    seeds = [seed(), seed(pair_id="p2-missing", kalshi_ticker="KXNOPE")]
    rts = routes(**{f"GET {K}/markets/KXTEST-26DEC05-A/orderbook": (BOOK_K, T0 + timedelta(seconds=2))})
    fc = FakeClient(rts)
    live = fetch_pair(seeds[0], KalshiAdapter(fc), PolymarketAdapter(fc))
    out = capture(seeds, FakeClient(rts), snapshots_dir=tmp_path, snapshot_id="20261205-170000")

    with (out / "manifest.json").open("r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    assert manifest["synthetic"] is False and manifest["edited_fields"] == []
    assert [(p["pair_id"], p["ok"]) for p in manifest["pairs"]] == [("p1", True), ("p2-missing", False)]
    assert len(list((out / "raw").glob("*.json"))) == len(manifest["entries"])
    assert list_snapshots(tmp_path) == ["20261205-170000"]

    snap = load_snapshot(snapshots_dir=tmp_path)  # latest
    assert snap.snapshot_id == "20261205-170000" and not snap.synthetic
    assert [s.pair_id for s in snap.seeds] == ["p1", "p2-missing"]
    replayed = snap.pair(snap.seeds[0])
    assert replayed.market_a.model_dump() == live.market_a.model_dump()
    assert replayed.market_b.model_dump() == live.market_b.model_dump()
    assert replayed.market_a.rules_sha256 == live.market_a.rules_sha256
    for side in Side:
        for mine, theirs in ((replayed.quotes.quotes_a, live.quotes.quotes_a), (replayed.quotes.quotes_b, live.quotes.quotes_b)):
            assert mine[side].mode == Mode.REPLAY
            assert mine[side].asks == theirs[side].asks and mine[side].bids == theirs[side].bids
            assert mine[side].fetched_at == theirs[side].fetched_at  # recorded time, not replay time
    assert replayed.quotes.skew_seconds == pytest.approx(2.0)
    with pytest.raises(DataMissing):  # recorded 404 replays as DATA_MISSING, never as a network call
        snap.pair(snap.seeds[1])


def test_snapshots_are_never_overwritten(tmp_path):
    capture([seed()], FakeClient(routes()), snapshots_dir=tmp_path, snapshot_id="20261205-170000")
    before = sorted(p.name for p in (tmp_path / "20261205-170000" / "raw").iterdir())
    with pytest.raises(FileExistsError):
        capture([seed()], FakeClient(routes()), snapshots_dir=tmp_path, snapshot_id="20261205-170000")
    assert sorted(p.name for p in (tmp_path / "20261205-170000" / "raw").iterdir()) == before


def test_synthetic_manifest_propagates_to_quotes_and_missing_flag_fails_closed(tmp_path):
    out = capture([seed()], FakeClient(routes()), snapshots_dir=tmp_path, snapshot_id="20261205-170000")
    path = out / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest.update(synthetic=True, edited_fields=["raw/003:orderbook_fp.no_dollars"])
    path.write_text(json.dumps(manifest), encoding="utf-8")
    snap = load_snapshot("20261205-170000", tmp_path)
    pair = snap.pair(snap.seeds[0])
    assert snap.synthetic and all(q.synthetic for q in pair.quotes.quotes_a.values())
    assert all(q.synthetic for q in pair.quotes.quotes_b.values())
    del manifest["synthetic"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert load_snapshot("20261205-170000", tmp_path).synthetic  # unlabeled data is never shown as real


def test_capture_from_non_live_client_is_marked_synthetic(tmp_path):
    out = capture([seed()], FakeClient(routes(), mode=Mode.REPLAY), snapshots_dir=tmp_path, snapshot_id="x")
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["synthetic"] is True


def test_load_snapshot_without_snapshots_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_snapshot(snapshots_dir=tmp_path)


def test_load_seeds_list_and_mapping(tmp_path):
    row = "- pair_id: p1\n  kalshi_ticker: KXTEST-1\n  poly_slug: some-slug\n  category: sports\n  prelabel: EQUIVALENT_NORMAL\n  poly_yes_outcome: Team A\n"
    a = tmp_path / "a.yaml"
    a.write_text(row, encoding="utf-8")
    b = tmp_path / "b.yaml"
    b.write_text("pairs:\n" + "".join("  " + ln + "\n" for ln in row.splitlines()), encoding="utf-8")
    for path in (a, b):
        (s,) = load_seeds(path)
        assert (s.pair_id, s.prelabel, s.poly_yes_outcome) == ("p1", PayoffLabel.EQUIVALENT_NORMAL, "Team A")


def test_cli_capture_without_seeds_reports_need(tmp_path, capsys):
    from basis.cli import main

    assert main(["capture", "--pairs", str(tmp_path / "missing.yaml")]) == 2
    assert "NEED:" in capsys.readouterr().err
