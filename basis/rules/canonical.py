"""Canonical rules text, SHA-256 fingerprint and quote normalization (SPEC §6). Pure, zero I/O.

Also holds the hybrid settlement-source pre-check.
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


# --- Hybrid settlement-source pre-check (SPEC §6) ----------------------------
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+", re.IGNORECASE)
_BARE_DOMAIN_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?$", re.IGNORECASE)

# Distinct observation stations: a market keyed to one can never equal a market keyed to another.
WEATHER_STATIONS: dict[str, tuple[str, ...]] = {
    "CENTRAL_PARK": (r"central\s+park", r"\bknyc\b"),
    "LAGUARDIA": (r"la\s?guardia", r"\bklga\b"),
    "JFK": (r"\bk?jfk\b", r"john\s+f\.?\s+kennedy"),
}


def domain_of(url: str) -> str:
    """Registrable-ish domain (last two labels), lower-case; '' when not a URL/domain."""
    u = (url or "").strip().lower()
    u = re.sub(r"^[a-z]+://", "", u)
    host = re.split(r"[/?#:\s]", u, maxsplit=1)[0].strip(".")
    if "." not in host:
        return ""
    return ".".join(host.split(".")[-2:])


def explicit_domains(text: str) -> set[str]:
    out = set()
    for m in _URL_RE.finditer(text or ""):
        d = domain_of(m.group(0).rstrip(".,;"))
        if d:
            out.add(d)
    stripped = (text or "").strip()
    if stripped and _BARE_DOMAIN_RE.match(stripped):
        d = domain_of(stripped)
        if d:
            out.add(d)
    return out


def weather_stations(text: str) -> set[str]:
    low = normalize(text).lower()
    return {
        name
        for name, patterns in WEATHER_STATIONS.items()
        if any(re.search(p, low) for p in patterns)
    }


def settlement_source_precheck(
    settlement_sources_a: list[dict] | None,
    rules_text_a: str,
    rules_text_b: str,
    resolution_source_b: str = "",
) -> tuple[str, bool]:
    """Return `(precheck_note, hard_conflict)`.

    The note records, per Kalshi settlement source, whether its name or domain appears in the
    Polymarket rules text. A missing string is informational only and never forces AMBIGUOUS.
    `hard_conflict` is True only on an explicit deterministic conflict:
      * both legs name weather stations and the station sets are disjoint, or
      * Kalshi lists official source URLs, Polymarket's RESOLUTION_SOURCE names explicit URLs,
        and the two share no domain.
    """
    text_b_low = normalize(rules_text_b).lower()
    notes: list[str] = []
    domains_a: set[str] = set()
    for src in settlement_sources_a or []:
        if not isinstance(src, dict):
            continue
        name = normalize(str(src.get("name") or ""))
        dom = domain_of(str(src.get("url") or ""))
        if dom:
            domains_a.add(dom)
        if not name and not dom:
            continue
        hits = []
        if name and name.lower() in text_b_low:
            hits.append("name")
        if dom and dom in text_b_low:
            hits.append("domain")
        label = f"{name or '?'} [{dom or 'no-url'}]"
        notes.append(f"{label}: {'FOUND(' + '+'.join(hits) + ')' if hits else 'NOT_FOUND'} in B")
    if not notes:
        notes.append("no Kalshi settlement_sources listed")

    hard = False
    st_a, st_b = weather_stations(rules_text_a), weather_stations(rules_text_b)
    if st_a and st_b and not (st_a & st_b):
        hard = True
        notes.append(
            f"HARD_CONFLICT weather stations A={sorted(st_a)} vs B={sorted(st_b)}"
        )
    domains_b = explicit_domains(resolution_source_b)
    if domains_a and domains_b and not (domains_a & domains_b):
        hard = True
        notes.append(
            f"HARD_CONFLICT official URLs A={sorted(domains_a)} vs B={sorted(domains_b)}"
        )
    return "; ".join(notes), hard
