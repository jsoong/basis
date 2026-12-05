"""Cross-venue quote skew guard (SPEC §4, §7). Pure.

<= 5.0 s OK; > 5.0 s refetch both books once in live mode, otherwise BLOCK: SKEW_TOO_LARGE.
"""
from __future__ import annotations

from typing import Literal

from basis.models import Mode

SKEW_MAX_S = 5.0


def skew_ok(skew_seconds: float, max_s: float = SKEW_MAX_S) -> bool:
    return skew_seconds <= max_s


def skew_action(
    skew_seconds: float,
    mode: Mode,
    already_refetched: bool = False,
    max_s: float = SKEW_MAX_S,
) -> Literal["OK", "REFETCH", "BLOCK"]:
    if skew_ok(skew_seconds, max_s):
        return "OK"
    if mode == Mode.LIVE and not already_refetched:
        return "REFETCH"
    return "BLOCK"
