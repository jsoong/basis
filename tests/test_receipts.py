"""Hash chain, tamper detection, and the 6-collection store (SPEC §10)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from basis.config import offline_settings
from basis.ledger.receipts import GENESIS, append_receipt, canonical_json, receipt_hash, verify_chain
from basis.ledger.store import COLLECTIONS, JsonlStore, StoreError, get_store

NOW = datetime(2026, 12, 5, 17, 0, tzinfo=timezone.utc)


def chain(store, n=4):
    return [append_receipt(store, "decision", {"i": i, "amount": "0.253760", "note": "café ✓"}, now=NOW) for i in range(n)]


def test_canonical_json_is_sorted_compact_and_keeps_unicode():
    assert canonical_json({"b": 1, "a": {"d": "é", "c": [1, 2]}}) == '{"a":{"c":[1,2],"d":"é"},"b":1}'


def test_chain_links_from_genesis_and_verifies(tmp_path):
    store = JsonlStore(tmp_path)
    assert str(verify_chain(store)) == "Chain verified: 0"
    rows = chain(store)
    assert rows[0]["prev_hash"] == GENESIS == "0" * 64
    assert [r["seq"] for r in rows] == [0, 1, 2, 3]
    for prev, cur in zip(rows, rows[1:]):
        assert cur["prev_hash"] == prev["hash"]
    assert all(len(r["hash"]) == 64 and r["hash"] == receipt_hash(r) for r in rows)
    status = verify_chain(store)
    assert status.ok and status.length == 4 and str(status) == "Chain verified: 4"
    assert store.find("receipts") == rows  # what is stored is exactly what was hashed
    # A second store instance over the same files continues the same chain.
    nxt = append_receipt(JsonlStore(tmp_path), "paper_trade", {"x": 1})
    assert nxt["seq"] == 4 and nxt["prev_hash"] == rows[-1]["hash"] and verify_chain(store).length == 5


def _rewrite(tmp_path, rows):
    with (tmp_path / "receipts.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


@pytest.mark.parametrize("tamper,bad_index", [
    (lambda rows: rows[1]["payload"].update(amount="9.999999"), 1),          # edited payload
    (lambda rows: rows[2].update(kind="paper_trade"), 2),                    # edited kind
    (lambda rows: rows[0].update(ts="2026-12-05T18:00:00+00:00"), 0),        # edited timestamp
    (lambda rows: rows.pop(1), 1),                                           # dropped receipt
    (lambda rows: rows.insert(1, rows.pop(2)), 1),                           # reordered
    (lambda rows: rows[3].update(prev_hash="0" * 64), 3),                    # relinked
])
def test_tampering_is_detected(tmp_path, tamper, bad_index):
    store = JsonlStore(tmp_path)
    rows = chain(store)
    tamper(rows)
    _rewrite(tmp_path, rows)
    status = verify_chain(store)
    assert not status.ok and status.bad_index == bad_index
    assert str(status).startswith(f"CHAIN BROKEN at #{bad_index}")


def test_rehashing_one_edited_receipt_still_breaks_the_next_link(tmp_path):
    store = JsonlStore(tmp_path)
    rows = chain(store)
    rows[1]["payload"]["amount"] = "9.999999"
    rows[1]["hash"] = receipt_hash(rows[1])
    _rewrite(tmp_path, rows)
    status = verify_chain(store)
    assert not status.ok and status.bad_index == 2
    assert verify_chain(rows[:2]).ok  # verify_chain also accepts a plain list


def test_jsonl_store_has_six_separate_collections(tmp_path):
    store = JsonlStore(tmp_path)
    assert COLLECTIONS == ("snapshots", "receipts", "review_queue", "paper_trades", "audits", "precedents")
    for name in COLLECTIONS:
        store.insert(name, {"id": name, "n": 1})
    assert sorted(p.name for p in tmp_path.glob("*.jsonl")) == sorted(f"{c}.jsonl" for c in COLLECTIONS)
    assert store.find("audits") == [{"id": "audits", "n": 1}]
    assert store.find("audits", id="nope") == []
    with pytest.raises(StoreError):
        store.insert("orders", {})
    assert store.update("review_queue", "id", "review_queue", {"status": "APPROVED"}) is True
    assert store.find("review_queue", status="APPROVED") == [{"id": "review_queue", "n": 1, "status": "APPROVED"}]
    assert store.update("review_queue", "id", "missing", {"status": "X"}) is False
    with pytest.raises(StoreError):  # receipts are append-only
        store.update("receipts", "id", "receipts", {"n": 2})


def test_get_store_falls_back_to_jsonl(tmp_path):
    assert get_store(offline_settings(), ledger_dir=tmp_path).backend == "JSONL"
    # An unreachable MongoDB must fall back (driver error or 3 s timeout), never raise.
    s = offline_settings(mongodb_uri="mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=200&connectTimeoutMS=200")
    store = get_store(s, ledger_dir=tmp_path)
    assert store.backend == "JSONL"
    store.insert("snapshots", {"snapshot_id": "s"})
    assert store.find("snapshots") == [{"snapshot_id": "s"}]
