"""Precedent memory (SPEC §11): always-on local Jaccard recall + optional Cognee adapter (Cognee
Cloud over plain HTTP when a service URL + API key are set, else the local `cognee` package).

The typed `Precedent` rows in the `precedents` collection are the source of truth. Cognee, when
enabled, only ranks them: stored text is prefixed `[PRECEDENT_ID:<id>]` and recalled chunks are
matched back to typed rows by that id. Any Cognee error or 15 s timeout falls back silently to
local Jaccard, so a review is never blocked on it.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field

from basis import config
from basis.models import Decision, Precedent

log = logging.getLogger(__name__)

DATASET = "basis_precedents"
TOP_K = 3
MIN_SCORE = 0.05
_ID_RE = re.compile(r"\[PRECEDENT_ID:([^\]\s]+)\]")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by for from if in is it of on or that the this to was will with yes no "
    "market resolve resolves contract".split()
)


# --- local Jaccard (pure) ---------------------------------------------------------------------
def tokens(text: str) -> frozenset[str]:
    return frozenset(t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) > 1 and t not in _STOP)


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def precedent_body(p: Precedent) -> str:
    return " ".join([p.category, p.title_a, p.title_b, p.human_label.value, p.key_difference, *p.quotes])


def precedent_text(p: Precedent) -> str:
    """Text handed to Cognee. The id prefix is how chunks are matched back to typed rows."""
    return f"[PRECEDENT_ID:{p.precedent_id}] {precedent_body(p)}"


def query_for(decision: Decision, title_a: str = "", title_b: str = "", category: str = "") -> str:
    """Recall query for a decision: titles, category, reasons, and what the verifier found."""
    parts = [category, title_a, title_b, decision.rules.label.value, *decision.reasons]
    for f in decision.rules.findings:
        parts += [f.explanation, f.quote_a.text, f.quote_b.text]
    return " ".join(p for p in parts if p)


def rank_local(precedents: list[Precedent], query: str, top_k: int = TOP_K) -> list[tuple[Precedent, float]]:
    q = tokens(query)
    scored = [(p, jaccard(q, tokens(precedent_body(p)))) for p in precedents]
    scored = [(p, s) for p, s in scored if s >= MIN_SCORE]
    scored.sort(key=lambda ps: (-ps[1], ps[0].created_at.isoformat(), ps[0].precedent_id))
    return scored[:top_k]


# --- Cognee v1 adapter ------------------------------------------------------------------------
def run_with_timeout(make_coro, timeout_s: float = config.COGNEE_TIMEOUT_S):
    """Run `asyncio.run(make_coro())` in a dedicated daemon worker thread with a hard timeout.

    Raises `TimeoutError` if the worker has not finished; the abandoned daemon thread cannot block
    the caller or interpreter exit.
    """
    box: dict = {}

    def work() -> None:
        try:
            box["value"] = asyncio.run(make_coro())
        except BaseException as exc:  # noqa: BLE001 - handed back to the caller
            box["error"] = exc

    t = threading.Thread(target=work, name="cognee-worker", daemon=True)
    t.start()
    t.join(timeout_s)
    if t.is_alive():
        raise TimeoutError(f"cognee call exceeded {timeout_s:g}s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _chunk_text(chunk) -> str:
    if isinstance(chunk, str):
        return chunk
    if isinstance(chunk, dict):
        return " ".join(_chunk_text(v) for v in chunk.values())
    if isinstance(chunk, (list, tuple)):
        return " ".join(_chunk_text(v) for v in chunk)
    for attr in ("text", "content", "search_result"):
        if hasattr(chunk, attr):
            return _chunk_text(getattr(chunk, attr))
    return str(chunk)


def ids_from_chunks(chunks) -> list[str]:
    """Precedent ids in chunk order, de-duplicated."""
    out: list[str] = []
    for pid in _ID_RE.findall(_chunk_text(chunks or [])):
        if pid not in out:
            out.append(pid)
    return out


class CogneeMemory:
    """Thin wrapper over `cognee.remember` / `cognee.recall` (CHUNKS, `self_improvement=False`)."""

    def __init__(self, settings, timeout_s: float = config.COGNEE_TIMEOUT_S):
        self.settings = settings
        self.timeout_s = timeout_s
        self._served = False

    def _configure_env(self) -> None:
        """Local Cognee needs BOTH providers set or it raises ProviderConfigMismatchError."""
        s = self.settings
        key = getattr(s, "gemini_api_key", "") or ""
        defaults = {
            "LLM_PROVIDER": getattr(s, "llm_provider", "") or "gemini",
            "LLM_MODEL": getattr(s, "llm_model", "") or "gemini/gemini-flash-latest",
            "LLM_API_KEY": getattr(s, "llm_api_key", "") or key,
            "EMBEDDING_PROVIDER": getattr(s, "embedding_provider", "") or "gemini",
            "EMBEDDING_MODEL": getattr(s, "embedding_model", "") or "gemini/gemini-embedding-001",
            "EMBEDDING_API_KEY": getattr(s, "embedding_api_key", "") or key,
        }
        for name, value in defaults.items():
            if value and not os.environ.get(name):
                os.environ[name] = value

    async def _ready(self):
        url = getattr(self.settings, "cognee_service_url", "") or ""
        api_key = getattr(self.settings, "cognee_api_key", "") or ""
        cloud = bool(url and api_key)
        if not cloud:
            self._configure_env()
        import cognee

        if cloud and not self._served:
            await cognee.serve(url=url, api_key=api_key)
            self._served = True
        return cognee

    def remember(self, precedent: Precedent) -> None:
        text = precedent_text(precedent)

        async def go():
            cognee = await self._ready()
            await cognee.remember(text, dataset_name=DATASET, self_improvement=False)

        run_with_timeout(go, self.timeout_s)

    def recall_ids(self, query: str, top_k: int = TOP_K) -> list[str]:
        async def go():
            cognee = await self._ready()
            from cognee import SearchType

            return await cognee.recall(
                query_text=query, datasets=[DATASET], query_type=SearchType.CHUNKS, top_k=top_k
            )

        return ids_from_chunks(run_with_timeout(go, self.timeout_s))


class CogneeCloudMemory:
    """Cognee Cloud over its HTTP API with `httpx`; needs no local `cognee` package.

    remember = `POST /api/v1/add` (multipart) + `POST /api/v1/cognify`; recall =
    `POST /api/v1/search` (CHUNKS). Each call has one overall `timeout_s` budget and raises on any
    transport / HTTP error, which `PrecedentMemory` turns into the local Jaccard fallback.
    """

    def __init__(self, settings, timeout_s: float = config.COGNEE_TIMEOUT_S, client=None):
        url = (getattr(settings, "cognee_service_url", "") or "").strip().rstrip("/")
        for suffix in ("/api/v1", "/api"):
            if url.endswith(suffix):
                url = url[: -len(suffix)]
        self.base_url = url
        self.api_key = getattr(settings, "cognee_api_key", "") or ""
        self.timeout_s = timeout_s
        self._client = client  # injectable httpx.Client (tests)

    def _post(self, path: str, deadline: float, **kwargs):
        import httpx

        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"cognee call exceeded {self.timeout_s:g}s")
        client = self._client or httpx
        resp = client.post(
            f"{self.base_url}/api/v1/{path}", headers={"X-Api-Key": self.api_key}, timeout=left, **kwargs
        )
        resp.raise_for_status()
        return resp

    def remember(self, precedent: Precedent) -> None:
        deadline = time.monotonic() + self.timeout_s
        name = "".join(c if c.isalnum() or c in "-_" else "_" for c in precedent.precedent_id) + ".txt"
        body = precedent_text(precedent).encode("utf-8")
        self._post("add", deadline, data={"datasetName": DATASET}, files=[("data", (name, body, "text/plain"))])
        self._post("cognify", deadline, json={"datasets": [DATASET], "runInBackground": True})

    def recall_ids(self, query: str, top_k: int = TOP_K) -> list[str]:
        deadline = time.monotonic() + self.timeout_s
        resp = self._post(
            "search", deadline,
            json={"searchType": "CHUNKS", "datasets": [DATASET], "query": query, "topK": top_k},
        )
        return ids_from_chunks(resp.json())


def make_cognee(settings):
    """Cloud HTTP adapter when both COGNEE_SERVICE_URL and COGNEE_API_KEY are set, else local."""
    if getattr(settings, "cognee_service_url", "") and getattr(settings, "cognee_api_key", ""):
        return CogneeCloudMemory(settings)
    return CogneeMemory(settings)


# --- facade -----------------------------------------------------------------------------------
@dataclass
class Recall:
    precedents: list[Precedent] = field(default_factory=list)
    scores: list[float | None] = field(default_factory=list)  # None = ranked by Cognee
    backend: str = "Local"


class PrecedentMemory:
    """Writes typed precedents to the store (always) and to Cognee (when enabled); recalls top-k."""

    def __init__(self, store, settings=None, cognee: CogneeMemory | CogneeCloudMemory | None = None):
        self.store = store
        self.cognee = cognee
        if cognee is None and settings is not None and getattr(settings, "cognee_enabled", False):
            self.cognee = make_cognee(settings)
        self.last_backend = "Local"

    def all(self) -> list[Precedent]:
        return [Precedent.model_validate(r) for r in self.store.find("precedents")]

    def remember(self, precedent: Precedent) -> str:
        """Returns the backends written, e.g. `Local` or `Local+Cognee`."""
        self.store.insert("precedents", precedent.model_dump(mode="json"))
        if self.cognee is not None:
            try:
                self.cognee.remember(precedent)
                return "Local+Cognee"
            except Exception as exc:  # noqa: BLE001 - silent fallback (SPEC §11)
                log.warning("Cognee remember failed (%s); precedent kept locally", type(exc).__name__)
        return "Local"

    def recall(self, query: str, top_k: int = TOP_K, exclude_pair_id: str | None = None) -> Recall:
        rows = [p for p in self.all() if p.pair_id != exclude_pair_id]
        if not rows:
            return Recall()
        if self.cognee is not None:
            try:
                by_id = {p.precedent_id: p for p in rows}
                hits = [by_id[i] for i in self.cognee.recall_ids(query, top_k) if i in by_id][:top_k]
                if hits:
                    self.last_backend = "Cognee"
                    return Recall(hits, [None] * len(hits), "Cognee")
            except Exception as exc:  # noqa: BLE001 - silent fallback (SPEC §11)
                log.warning("Cognee recall failed (%s); using local Jaccard", type(exc).__name__)
        ranked = rank_local(rows, query, top_k)
        self.last_backend = "Local"
        return Recall([p for p, _ in ranked], [s for _, s in ranked], "Local")
