"""Offline replay: serve a frozen snapshot through the same adapters (SPEC §4, hard rule 3)."""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path

from basis.adapters.base import HttpError, HttpResult, PairData, fetch_pair, parse_dt, request_key, utcnow
from basis.adapters.kalshi import KalshiAdapter
from basis.adapters.polymarket import PolymarketAdapter
from basis.adapters.snapshot import MANIFEST
from basis.config import SNAPSHOTS_DIR
from basis.models import Mode, SeedPair


class ReplayClient:
    """HttpClient over recorded entries. Repeated requests replay in recorded order (last one repeats).

    A request that was never recorded raises HttpError(404): replay never touches the network.
    """

    mode = Mode.REPLAY

    def __init__(self, entries: list[dict], synthetic: bool = False):
        self.synthetic = synthetic
        self._by_key: dict[str, list[dict]] = {}
        for e in entries:
            self._by_key.setdefault(e["key"], []).append(e)
        self._pos: dict[str, int] = {}
        self._lock = threading.Lock()

    def get(self, url: str, params: dict | None = None) -> HttpResult:
        key = request_key(url, params)
        with self._lock:
            rows = self._by_key.get(key)
            if not rows:
                raise HttpError(404, url, "(not in snapshot)")
            i = min(self._pos.get(key, 0), len(rows) - 1)
            self._pos[key] = i + 1
            entry = rows[i]
        if int(entry.get("status") or 200) >= 400 or int(entry.get("status") or 200) == 0:
            raise HttpError(int(entry["status"]), url, "(recorded)")
        return HttpResult(data=entry.get("data"), fetched_at=parse_dt(entry.get("fetched_at")) or utcnow())

    def rewind(self) -> None:
        with self._lock:
            self._pos.clear()


@dataclass
class Snapshot:
    snapshot_id: str
    path: Path
    manifest: dict
    client: ReplayClient

    @property
    def synthetic(self) -> bool:
        return bool(self.manifest.get("synthetic"))

    @property
    def seeds(self) -> list[SeedPair]:
        return [SeedPair.model_validate(s) for s in self.manifest.get("seeds") or []]

    def adapters(self) -> tuple[KalshiAdapter, PolymarketAdapter]:
        return KalshiAdapter(self.client), PolymarketAdapter(self.client)

    def pair(self, seed: SeedPair) -> PairData:
        self.client.rewind()
        kalshi, poly = self.adapters()
        return fetch_pair(seed, kalshi, poly)


def list_snapshots(snapshots_dir: Path | None = None) -> list[str]:
    root = Path(snapshots_dir) if snapshots_dir else SNAPSHOTS_DIR
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if (p / MANIFEST).is_file())


def load_snapshot(snapshot_id: str | None = None, snapshots_dir: Path | None = None) -> Snapshot:
    """Load `snapshot_id` (or the latest one). Raises FileNotFoundError if none exists."""
    root = Path(snapshots_dir) if snapshots_dir else SNAPSHOTS_DIR
    if not snapshot_id:
        ids = list_snapshots(root)
        if not ids:
            raise FileNotFoundError(f"no snapshots under {root}")
        snapshot_id = ids[-1]
    path = root / snapshot_id
    with (path / MANIFEST).open("r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    entries = []
    for row in manifest.get("entries") or []:
        with (path / row["file"]).open("r", encoding="utf-8") as fh:
            entries.append(json.load(fh))
    # Fail closed: a manifest without an explicit `"synthetic": false` is treated as synthetic.
    synthetic = manifest.get("synthetic") is not False
    manifest["synthetic"] = synthetic
    return Snapshot(snapshot_id=snapshot_id, path=path, manifest=manifest, client=ReplayClient(entries, synthetic))
