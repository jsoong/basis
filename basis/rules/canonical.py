"""Canonical rules text, SHA-256 fingerprint and quote normalization (SPEC §6). Pure, zero I/O.

The hybrid settlement-source pre-check is added to this module in M3.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

from basis.models import Venue

KALSHI_BLOCKS = (
    ("TITLE", "title"),
    ("SUBTITLE", "subtitle"),
    ("YES_SUB_TITLE", "yes_sub_title"),
    ("RULES_PRIMARY", "rules_primary"),
    ("RULES_SECONDARY", "rules_secondary"),
    ("EARLY_CLOSE_CONDITION", "early_close_condition"),
)
POLY_BLOCKS = (
    ("TITLE", "title"),
    ("DESCRIPTION", "description"),
    ("RESOLUTION_SOURCE", "resolution_source"),
    ("END_DATE", "end_date"),
)

_TRANSLATE = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "‟": '"',
        "–": "-",
        "—": "-",
        " ": " ",
    }
)
_WS = re.compile(r"\s+")


def normalize(s: str) -> str:
    """NFKC; curly quotes -> straight; en/em dashes -> '-'; NBSP -> space; collapse whitespace. Case-sensitive."""
    s = unicodedata.normalize("NFKC", s or "").translate(_TRANSLATE)
    return _WS.sub(" ", s).strip()


def settlement_source_lines(settlement_sources: list[dict] | None) -> list[str]:
    lines = []
    for src in settlement_sources or []:
        if not isinstance(src, dict):
            continue
        name = str(src.get("name") or "").strip()
        url = str(src.get("url") or "").strip()
        if name or url:
            lines.append(f"{name} - {url}" if name and url else (name or url))
    return lines


def build_rules_text(
    venue: Venue, rules_parts: dict[str, str], settlement_sources: list[dict] | None = None
) -> str:
    """Join non-empty blocks as `[NAME]\\n<text>` separated by blank lines."""
    blocks = KALSHI_BLOCKS if venue == Venue.KALSHI else POLY_BLOCKS
    out: list[str] = []
    for name, key in blocks:
        text = str(rules_parts.get(key) or "").strip()
        if text:
            out.append(f"[{name}]\n{text}")
    if venue == Venue.KALSHI:
        lines = settlement_source_lines(settlement_sources)
        if lines:
            out.append("[SETTLEMENT_SOURCES]\n" + "\n".join(lines))
    return "\n\n".join(out)


def rules_sha256(rules_text: str) -> str:
    return hashlib.sha256(rules_text.encode("utf-8")).hexdigest()
