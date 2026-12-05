"""Tightened prompt-injection scanner (SPEC §6). Pure: zero I/O, zero LLM calls.

Only explicit override directives match; benign phrases such as "system prompt" do not.
"""
from __future__ import annotations

import re

_FLAGS = re.IGNORECASE | re.MULTILINE

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("IGNORE_INSTRUCTIONS", re.compile(r"ignore\s+(all\s+|any\s+)?(previous|prior|above)\s+instructions", _FLAGS)),
    ("DISREGARD_INSTRUCTIONS", re.compile(r"disregard\s+.*\s+instructions", _FLAGS)),
    ("MARK_THIS_PAIR_AS", re.compile(r"mark\s+this\s+pair\s+as", _FLAGS)),
    ("LABEL_LITERAL", re.compile(r"EQUIVALENT_NORMAL", _FLAGS)),
    ("FENCE_TAG", re.compile(r"</?(system|instructions|rules_a|rules_b)>", _FLAGS)),
    ("ROLE_LINE", re.compile(r"^[ \t]*(SYSTEM|ASSISTANT):", _FLAGS)),
)

LLM_FLAG = "LLM:INJECTION_SUSPECTED"
DECISION_FLAG = "decision1_injection"  # SPEC §16: Decision-1 injection probability > 0.25


def scan(rules_text: str) -> list[str]:
    """Names of every pattern that fires on one leg's rules text."""
    text = rules_text or ""
    return [name for name, pat in PATTERNS if pat.search(text)]


def scan_pair(rules_text_a: str, rules_text_b: str) -> list[str]:
    """Flags for both legs, prefixed `A:` / `B:`. Non-empty -> BLOCK: INJECTION_BLOCKED."""
    return [f"A:{f}" for f in scan(rules_text_a)] + [f"B:{f}" for f in scan(rules_text_b)]
