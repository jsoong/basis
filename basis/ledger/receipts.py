"""SHA-256 hash-chained receipts over canonical JSON (SPEC §10).

Each receipt commits to `{seq, kind, ts, payload, prev_hash}`; the first `prev_hash` is 64 zeros.
`verify_chain()` recomputes every link, so any edited, dropped or reordered receipt is detected.
"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

GENESIS = "0" * 64
COLLECTION = "receipts"
_HASHED_FIELDS = ("seq", "kind", "ts", "payload", "prev_hash")
_lock = threading.Lock()


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def receipt_hash(receipt: dict) -> str:
    body = {k: receipt.get(k) for k in _HASHED_FIELDS}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def _rows(source) -> list[dict]:
    rows = source if isinstance(source, list) else source.find(COLLECTION)
    return list(rows)


def append_receipt(store, kind: str, payload: dict, now: datetime | None = None) -> dict:
    """Append one receipt linked to the current chain head and return it."""
    # Round-trip through JSON so what is hashed is exactly what any backend stores.
    payload = json.loads(json.dumps(payload, ensure_ascii=False))
    with _lock:
        rows = _rows(store)
        prev = rows[-1]["hash"] if rows else GENESIS
        receipt = {
            "seq": len(rows),
            "kind": kind,
            "ts": (now or datetime.now(timezone.utc)).isoformat(),
            "payload": payload,
            "prev_hash": prev,
        }
        receipt["hash"] = receipt_hash(receipt)
        store.insert(COLLECTION, receipt)
    return receipt


@dataclass(frozen=True)
class ChainStatus:
    ok: bool
    length: int
    bad_index: int | None = None
    error: str = ""

    def __str__(self) -> str:
        if self.ok:
            return f"Chain verified: {self.length}"
        return f"CHAIN BROKEN at #{self.bad_index}: {self.error}"


def verify_chain(source) -> ChainStatus:
    """Verify every link of the chain held in a store (or a plain list of receipts)."""
    rows = _rows(source)
    prev = GENESIS
    for i, r in enumerate(rows):
        if r.get("seq") != i:
            return ChainStatus(False, len(rows), i, f"seq {r.get('seq')!r} != {i}")
        if r.get("prev_hash") != prev:
            return ChainStatus(False, len(rows), i, "prev_hash does not match previous receipt")
        if r.get("hash") != receipt_hash(r):
            return ChainStatus(False, len(rows), i, "hash does not match receipt content")
        prev = r["hash"]
    return ChainStatus(True, len(rows))
