"""Pure 5-label derivation (SPEC §6). Zero I/O, zero LLM calls. Strict precedence:

1. settlement-source hard conflict            -> INCOMPARABLE
2. any Tier 1 DIFFERENT                       -> INCOMPARABLE
3. both A_NARROWER and B_NARROWER appear      -> INCOMPARABLE
4. resolution_source is A/B_NARROWER          -> AMBIGUOUS (a source difference never induces a subset)
5. any Tier 1 UNCLEAR (or a missing dimension)-> AMBIGUOUS
6. remaining A_NARROWER -> SUBSET_A_IN_B; remaining B_NARROWER -> SUBSET_B_IN_A
7. all three SAME                             -> EQUIVALENT_NORMAL
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

from basis.models import PayoffLabel, Relation, Tier1Finding

DIMENSIONS = ("event_definition", "resolution_source", "cutoff_time")
_NARROWER = (Relation.A_NARROWER, Relation.B_NARROWER)


def derive_label_from_pairs(
    pairs: Iterable[tuple[str, Relation]], settlement_source_hard_conflict: bool = False
) -> PayoffLabel:
    pairs = [(d, Relation(r)) for d, r in pairs]
    if settlement_source_hard_conflict:
        return PayoffLabel.INCOMPARABLE
    relations = [r for _, r in pairs]
    if Relation.DIFFERENT in relations:
        return PayoffLabel.INCOMPARABLE
    if Relation.A_NARROWER in relations and Relation.B_NARROWER in relations:
        return PayoffLabel.INCOMPARABLE
    if any(d == "resolution_source" and r in _NARROWER for d, r in pairs):
        return PayoffLabel.AMBIGUOUS
    seen = {d for d, _ in pairs}
    if Relation.UNCLEAR in relations or any(d not in seen for d in DIMENSIONS):
        return PayoffLabel.AMBIGUOUS  # a missing dimension is treated as UNCLEAR (fail closed)
    if Relation.A_NARROWER in relations:
        return PayoffLabel.SUBSET_A_IN_B
    if Relation.B_NARROWER in relations:
        return PayoffLabel.SUBSET_B_IN_A
    return PayoffLabel.EQUIVALENT_NORMAL


def derive_label(
    findings: Iterable[Tier1Finding], settlement_source_hard_conflict: bool = False
) -> PayoffLabel:
    return derive_label_from_pairs(
        [(f.dimension, f.relation) for f in findings], settlement_source_hard_conflict
    )


def derive_label_from_relations(
    relations: Mapping[str, Relation], settlement_source_hard_conflict: bool = False
) -> PayoffLabel:
    """Used by human review: re-derive after a reviewer resolves UNCLEAR dimensions."""
    return derive_label_from_pairs(list(relations.items()), settlement_source_hard_conflict)
