"""Pure quote gate (SPEC §6). Zero I/O, zero LLM calls.

A quote passes iff, after `normalize`, it has `len >= 12`, `word_count >= 3`, and is an exact
case-sensitive substring of its OWN leg's normalized rules text. `(start, end)` are offsets into
that normalized text.
"""
from __future__ import annotations

from basis.models import Quote, Relation, Tier1Finding, Tier2Disclosure
from basis.rules.canonical import normalize

MIN_QUOTE_CHARS = 12
MIN_QUOTE_WORDS = 3


def verify_quote(quote: Quote, rules_text: str) -> Quote:
    """Return a copy with `verified`, `start`, `end` set against this leg's rules text."""
    nq = normalize(quote.text)
    failed = quote.model_copy(update={"verified": False, "start": None, "end": None})
    if len(nq) < MIN_QUOTE_CHARS or len(nq.split()) < MIN_QUOTE_WORDS:
        return failed
    idx = normalize(rules_text).find(nq)
    if idx < 0:
        return failed
    return quote.model_copy(update={"verified": True, "start": idx, "end": idx + len(nq)})


def _is_blank(quote: Quote) -> bool:
    return not normalize(quote.text)


def gate_tier1(
    findings: list[Tier1Finding], rules_text_a: str, rules_text_b: str
) -> tuple[list[Tier1Finding], list[str]]:
    """Verify every Tier 1 quote. Returns `(findings, failures)`.

    `failures` lists `"<dimension>.quote_a|quote_b"`; non-empty -> QUOTE_UNVERIFIED.
    A blank quote is tolerated only on an `UNCLEAR` finding (a leg that is silent on the dimension
    has nothing to quote); that finding can only ever yield AMBIGUOUS, never a tradeable label.
    """
    out: list[Tier1Finding] = []
    failures: list[str] = []
    for f in findings:
        qa = verify_quote(f.quote_a, rules_text_a)
        qb = verify_quote(f.quote_b, rules_text_b)
        for name, q in (("quote_a", qa), ("quote_b", qb)):
            if q.verified:
                continue
            if f.relation == Relation.UNCLEAR and _is_blank(q):
                continue
            failures.append(f"{f.dimension}.{name}")
        out.append(f.model_copy(update={"quote_a": qa, "quote_b": qb}))
    return out, failures


def gate_tier2(
    tier2: list[Tier2Disclosure], rules_text_a: str, rules_text_b: str
) -> list[Tier2Disclosure]:
    """A failed Tier 2 quote is dropped (`None`) and bumps the disclosure to severity `high`."""
    out: list[Tier2Disclosure] = []
    for d in tier2:
        update: dict = {}
        bump = False
        for name, text in (("quote_a", rules_text_a), ("quote_b", rules_text_b)):
            q = getattr(d, name)
            if q is None:
                continue
            v = verify_quote(q, text)
            if v.verified:
                update[name] = v
            else:
                update[name] = None
                bump = True
        if bump:
            update["severity"] = "high"
        out.append(d.model_copy(update=update))
    return out
