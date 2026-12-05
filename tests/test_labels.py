"""Pure 5-label derivation truth table (SPEC §6)."""
from __future__ import annotations

import itertools

import pytest

from basis.models import PayoffLabel as L
from basis.models import Quote, Relation, Tier1Finding
from basis.rules.labels import DIMENSIONS, derive_label, derive_label_from_relations

S, A, B, D, U = (
    Relation.SAME,
    Relation.A_NARROWER,
    Relation.B_NARROWER,
    Relation.DIFFERENT,
    Relation.UNCLEAR,
)


def findings(event, source, cutoff):
    q = Quote(text="")
    return [
        Tier1Finding(dimension=d, relation=r, quote_a=q, quote_b=q, explanation="")
        for d, r in zip(DIMENSIONS, (event, source, cutoff))
    ]


# (event_definition, resolution_source, cutoff_time, hard_conflict) -> label
TABLE = [
    (S, S, S, False, L.EQUIVALENT_NORMAL),  # rule 7
    (S, S, S, True, L.INCOMPARABLE),  # rule 1 beats everything
    (A, S, S, True, L.INCOMPARABLE),
    (D, S, S, False, L.INCOMPARABLE),  # rule 2
    (S, D, S, False, L.INCOMPARABLE),
    (S, S, D, False, L.INCOMPARABLE),
    (D, U, S, False, L.INCOMPARABLE),  # DIFFERENT beats UNCLEAR
    (A, S, B, False, L.INCOMPARABLE),  # rule 3
    (B, S, A, False, L.INCOMPARABLE),
    (A, B, S, False, L.INCOMPARABLE),  # rule 3 beats rule 4
    (U, A, B, False, L.INCOMPARABLE),  # rule 3 beats rule 5
    (S, A, S, False, L.AMBIGUOUS),  # rule 4: source never induces a subset
    (S, B, S, False, L.AMBIGUOUS),
    (A, A, S, False, L.AMBIGUOUS),
    (B, B, B, False, L.AMBIGUOUS),
    (U, S, S, False, L.AMBIGUOUS),  # rule 5
    (S, U, S, False, L.AMBIGUOUS),
    (S, S, U, False, L.AMBIGUOUS),  # R9
    (A, S, U, False, L.AMBIGUOUS),  # UNCLEAR beats subset
    (A, S, S, False, L.SUBSET_A_IN_B),  # rule 6
    (S, S, A, False, L.SUBSET_A_IN_B),
    (A, S, A, False, L.SUBSET_A_IN_B),
    (B, S, S, False, L.SUBSET_B_IN_A),
    (S, S, B, False, L.SUBSET_B_IN_A),
    (B, S, B, False, L.SUBSET_B_IN_A),
]


@pytest.mark.parametrize("event,source,cutoff,hard,expected", TABLE)
def test_truth_table(event, source, cutoff, hard, expected):
    assert derive_label(findings(event, source, cutoff), hard) == expected


def test_exhaustive_invariants():
    """All 125 combinations: only 3x SAME is EQUIVALENT_NORMAL; subsets need a clean source."""
    for combo in itertools.product((S, A, B, D, U), repeat=3):
        label = derive_label(findings(*combo), False)
        assert (label == L.EQUIVALENT_NORMAL) == (combo == (S, S, S))
        if label in (L.SUBSET_A_IN_B, L.SUBSET_B_IN_A):
            assert combo[1] == S and D not in combo and U not in combo
        assert derive_label(findings(*combo), True) == L.INCOMPARABLE


def test_missing_dimension_fails_closed():
    assert derive_label(findings(S, S, S)[:2], False) == L.AMBIGUOUS
    assert derive_label([], False) == L.AMBIGUOUS
    assert derive_label([], True) == L.INCOMPARABLE


def test_duplicate_dimension_cannot_hide_a_difference():
    fs = findings(S, S, S) + findings(D, S, S)[:1]
    assert derive_label(fs, False) == L.INCOMPARABLE


def test_reviewer_resolution_rederives():
    rel = dict(zip(DIMENSIONS, (S, S, U)))
    assert derive_label_from_relations(rel) == L.AMBIGUOUS
    rel["cutoff_time"] = S
    assert derive_label_from_relations(rel) == L.EQUIVALENT_NORMAL
    rel["cutoff_time"] = B
    assert derive_label_from_relations(rel) == L.SUBSET_B_IN_A
