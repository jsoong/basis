"""Snapshot capture: raw venue responses + `manifest.json` under `data/snapshots/<UTC id>/` (SPEC §4).

Snapshots are never overwritten. Captured snapshots are `"synthetic": false`; any hand-edited
snapshot MUST set `"synthetic": true` and list `"edited_fields"`.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import yaml

from basis.adapters.base import (
    AdapterError,
    HttpClient,
    HttpError,
    HttpResult,
    fetch_pair,
    request_key,
    utcnow,
)
from basis.adapters.kalshi import KalshiAdapter
from basis.adapters.polymarket import PolymarketAdapter
from basis.config import SEEDS_PATH, SNAPSHOTS_DIR
from basis.models import Mode, SeedPair

MANIFEST = "manifest.json"
RAW_DIR = "raw"


def load_seeds(path: Path | None = None) -> list[SeedPair]:
    """Read `pairs.yaml` (a top-level list, or a mapping with a `pairs:` list). Never edits it."""
    path = Path(path) if path else SEEDS_PATH
    with path.open("r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    rows = doc.get("pairs") if isinstance(doc, dict) else doc
    return [SeedPair.model_validate(r) for r in (rows or [])]


class RecordingClient:
    """Wraps a live client and remembers every response (including HTTP errors) in call order."""

    def __init__(self, inner: HttpClient):
        self.inner = inner
        self.mode = inner.mode
        self.synthetic = inner.synthetic
        self.entries: list[dict] = []
        self._lock = threading.Lock()

    def get(self, url: str, params: dict | None = None) -> HttpResult:
        entry = {"key": request_key(url, params), "url": url, "params": params or {}}
        try:
            res = self.inner.get(url, params)
        except HttpError as exc:
            entry.update(status=exc.status, fetched_at=utcnow().isoformat(), data=None)
            with self._lock:
                self.entries.append(entry)
            raise
        entry.update(status=200, fetched_at=res.fetched_at.isoformat(), data=res.data)
        with self._lock:
            self.entries.append(entry)
        return res


def _slug(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", key.split("://", 1)[-1]).strip("_")[:80]


def new_snapshot_id() -> str:
    return utcnow().strftime("%Y%m%d-%H%M%S")


def write_snapshot(
    entries: list[dict],
    seeds: list[SeedPair],
    pair_status: list[dict],
    *,
    snapshots_dir: Path | None = None,
    snapshot_id: str | None = None,
    synthetic: bool = False,
    edited_fields: list[str] | None = None,
) -> Path:
    """Write one snapshot directory. Raises FileExistsError rather than overwrite an existing one."""
    root = Path(snapshots_dir) if snapshots_dir else SNAPSHOTS_DIR
    snapshot_id = snapshot_id or new_snapshot_id()
    out = root / snapshot_id
    root.mkdir(parents=True, exist_ok=True)
    out.mkdir(exist_ok=False)
    (out / RAW_DIR).mkdir()
    index = []
    for i, entry in enumerate(entries):
        name = f"{i:03d}_{_slug(entry['key'])}.json"
        with (out / RAW_DIR / name).open("x", encoding="utf-8") as fh:
            json.dump(entry, fh, ensure_ascii=False, indent=1)
        index.append({"key": entry["key"], "file": f"{RAW_DIR}/{name}", "status": entry["status"]})
    manifest = {
        "snapshot_id": snapshot_id,
        "captured_at": utcnow().isoformat(),
        "synthetic": bool(synthetic),
        "edited_fields": list(edited_fields or []),
        "pairs": pair_status,
        "seeds": [s.model_dump(mode="json") for s in seeds],
        "entries": index,
    }
    with (out / MANIFEST).open("x", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
    return out


def capture(
    seeds: list[SeedPair],
    client: HttpClient,
    *,
    snapshots_dir: Path | None = None,
    snapshot_id: str | None = None,
) -> Path:
    """Fetch markets + both books for every seed pair through `client` and freeze the raw responses."""
    rec = RecordingClient(client)
    kalshi, poly = KalshiAdapter(rec), PolymarketAdapter(rec)
    status = []
    for seed in seeds:
        row = {"pair_id": seed.pair_id, "ok": True, "error": None, "skew_seconds": None}
        try:
            pair = fetch_pair(seed, kalshi, poly)
            row["skew_seconds"] = pair.quotes.skew_seconds
        except (AdapterError, HttpError) as exc:
            row.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        status.append(row)
    synthetic = client.mode != Mode.LIVE or client.synthetic  # only a real live capture is non-synthetic
    return write_snapshot(
        rec.entries, seeds, status, snapshots_dir=snapshots_dir, snapshot_id=snapshot_id, synthetic=synthetic
    )
