"""Exact Clopper-Pearson autonomy gate (SPEC §8). Pure: no I/O.

The gate only ever opens (`SCALED`) on an IID_RANDOM sample of `route == AUTO` audits. Hand-seeded
readouts are illustrative; games sharing one Kalshi series rule template are correlated, not
independent trials.
"""
from __future__ import annotations

from scipy.stats import beta

from basis.models import GateState, SamplingRegime

GATE_CONFIDENCE = 0.95
BREAK_EVEN_RATE = 0.03  # GATE_ASSUMED_EDGE / (GATE_ASSUMED_EDGE + GATE_LOSS) = 0.03 / 1.00


def clopper_pearson_ub(n: int, k: int, confidence: float = GATE_CONFIDENCE) -> float:
    """One-sided upper bound on the false-equivalence rate after k failures in n audits."""
    if n <= 0 or k >= n:
        return 1.0
    return float(beta.ppf(confidence, k + 1, n - k))


def gate_state(
    n: int,
    k: int,
    regime: SamplingRegime = SamplingRegime.HAND_SEEDED_ILLUSTRATIVE,
    break_even: float = BREAK_EVEN_RATE,
) -> GateState:
    ub = clopper_pearson_ub(n, k)
    iid = regime == SamplingRegime.IID_RANDOM
    return GateState(
        n_audited=n,
        k_false_equiv=k,
        upper_bound_95=ub,
        break_even_rate=break_even,
        sampling_regime=regime,
        stage="SCALED" if (ub < break_even and iid) else "PILOT",
        illustrative=not iid,
    )


def gate_from_audits(audits) -> GateState:
    """Gate state from `AuditRecord` rows of the separate `audits` collection (route == AUTO only).

    The sample counts as IID_RANDOM only if every row says so; one hand-seeded row makes the whole
    readout illustrative, which keeps the gate in PILOT.
    """
    rows = list(audits)
    n = len(rows)
    k = sum(1 for a in rows if a.false_equivalence)
    iid = n > 0 and all(a.sampling_regime == SamplingRegime.IID_RANDOM for a in rows)
    return gate_state(n, k, SamplingRegime.IID_RANDOM if iid else SamplingRegime.HAND_SEEDED_ILLUSTRATIVE)
