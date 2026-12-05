"""Six separate ledger collections behind one small interface (SPEC §10).

`MongoStore` (3 s server-selection timeout) with a transparent `JsonlStore` fallback under
`data/ledger/*.jsonl`. Documents are plain JSON dicts (`model_dump(mode="json")`).
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Protocol

from basis.config import LEDGER_DIR, MONGO_TIMEOUT_MS

log = logging.getLogger(__name__)

COLLECTIONS = ("snapshots", "receipts", "review_queue", "paper_trades", "audits", "precedents")
APPEND_ONLY = ("receipts",)


class StoreError(Exception):
    pass


def _check(collection: str) -> None:
    if collection not in COLLECTIONS:
        raise StoreError(f"unknown collection {collection!r}")


class Store(Protocol):
    backend: str

    def insert(self, collection: str, doc: dict) -> None: ...

    def find(self, collection: str, **equals) -> list[dict]: ...

    def update(self, collection: str, key_field: str, key: str, patch: dict) -> bool: ...


class JsonlStore:
    """One JSON-lines file per collection. Rows come back in insertion order."""

    backend = "JSONL"

    def __init__(self, ledger_dir: Path | None = None):
        self.dir = Path(ledger_dir) if ledger_dir else LEDGER_DIR
        self._lock = threading.Lock()

    def _path(self, collection: str) -> Path:
        _check(collection)
        return self.dir / f"{collection}.jsonl"

    def _read(self, collection: str) -> list[dict]:
        path = self._path(collection)
        if not path.is_file():
            return []
        with path.open("r", encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def insert(self, collection: str, doc: dict) -> None:
        path = self._path(collection)
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(doc, ensure_ascii=False) + "\n")

    def find(self, collection: str, **equals) -> list[dict]:
        with self._lock:
            rows = self._read(collection)
        return [r for r in rows if all(r.get(k) == v for k, v in equals.items())]

    def update(self, collection: str, key_field: str, key: str, patch: dict) -> bool:
        if collection in APPEND_ONLY:
            raise StoreError(f"{collection} is append-only")
        path = self._path(collection)
        with self._lock:
            rows = self._read(collection)
            hit = False
            for r in rows:
                if r.get(key_field) == key:
                    r.update(patch)
                    hit = True
            if hit:
                tmp = path.with_suffix(".jsonl.tmp")
                with tmp.open("w", encoding="utf-8", newline="\n") as fh:
                    for r in rows:
                        fh.write(json.dumps(r, ensure_ascii=False) + "\n")
                tmp.replace(path)
        return hit


class MongoStore:
    """MongoDB Atlas backend. The constructor pings; any failure raises so the caller can fall back."""

    backend = "MongoDB"

    def __init__(self, uri: str, db_name: str = "basis", timeout_ms: int = MONGO_TIMEOUT_MS):
        from pymongo import MongoClient

        self._client = MongoClient(uri, serverSelectionTimeoutMS=timeout_ms)
        self._client.admin.command("ping")
        self._db = self._client[db_name]

    def insert(self, collection: str, doc: dict) -> None:
        _check(collection)
        self._db[collection].insert_one(dict(doc))  # copy: pymongo adds `_id` in place

    def find(self, collection: str, **equals) -> list[dict]:
        _check(collection)
        return list(self._db[collection].find(dict(equals), {"_id": 0}).sort("_id", 1))

    def update(self, collection: str, key_field: str, key: str, patch: dict) -> bool:
        _check(collection)
        if collection in APPEND_ONLY:
            raise StoreError(f"{collection} is append-only")
        return self._db[collection].update_many({key_field: key}, {"$set": dict(patch)}).matched_count > 0


def get_store(settings=None, ledger_dir: Path | None = None) -> Store:
    """MongoStore when `MONGODB_URI` is set and reachable within 3 s; otherwise JsonlStore."""
    uri = getattr(settings, "mongodb_uri", "") if settings is not None else ""
    if uri:
        try:
            return MongoStore(uri, getattr(settings, "mongodb_db", "basis") or "basis")
        except Exception as exc:  # noqa: BLE001 - any driver/network failure falls back
            log.warning("MongoDB unavailable (%s); falling back to JsonlStore", type(exc).__name__)
    return JsonlStore(ledger_dir)
