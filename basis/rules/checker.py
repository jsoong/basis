"""Two-tier quote-verified rules checker (SPEC §6).

Order: fingerprint -> settlement-source pre-check -> injection regex -> (cache | LLM, 1x retry)
-> pure quote gate (1x repair) -> pure label derivation. The LLM never picks the label.
"""
from __future__ import annotations

from datetime import datetime, timezone

from basis.config import DECISION_INJECTION_MAX, PROMPT_VERSION
from basis.models import (
    Mode,
    PayoffLabel,
    Quote,
    RulesCheckResult,
    Tier1Finding,
    Tier2Disclosure,
    VenueMarket,
)
from basis.rules import injection
from basis.rules.canonical import rules_sha256, settlement_source_precheck
from basis.rules.labels import derive_label
from basis.rules.llm import (
    DecisionGate,
    DecisionResult,
    LLMError,
    RulesLLM,
    VerdictCache,
    output_sha256,
)
from basis.rules.prompt import LLMRulesOutput, build_prompt, build_repair_prompt
from basis.rules.quote_gate import gate_tier1, gate_tier2


def _to_findings(out: LLMRulesOutput) -> list[Tier1Finding]:
    return [
        Tier1Finding(
            dimension=f.dimension,
            relation=f.relation,
            quote_a=Quote(text=f.quote_a or "", source_field="rules_a"),
            quote_b=Quote(text=f.quote_b or "", source_field="rules_b"),
            explanation=f.explanation,
        )
        for f in out.findings
    ]


def _to_tier2(out: LLMRulesOutput) -> list[Tier2Disclosure]:
    return [
        Tier2Disclosure(
            topic=d.topic,
            differs=d.differs,
            severity=d.severity,
            quote_a=Quote(text=d.quote_a, source_field="rules_a") if d.quote_a else None,
            quote_b=Quote(text=d.quote_b, source_field="rules_b") if d.quote_b else None,
            summary=d.summary,
        )
        for d in out.tier2
    ]


def _extract_with_retry(llm: RulesLLM, prompt: str) -> LLMRulesOutput:
    try:
        return llm.extract(prompt)
    except LLMError:
        return llm.extract(prompt)  # exactly one retry; a second failure propagates


def check_rules(
    pair_id: str,
    market_a: VenueMarket,
    market_b: VenueMarket,
    llm: RulesLLM | None = None,
    *,
    model: str | None = None,
    mode: Mode = Mode.REPLAY,
    cache: VerdictCache | None = None,
    decision: DecisionGate | None = None,
    now: datetime | None = None,
    live_llm: bool = False,
) -> RulesCheckResult:
    """Run the full check for one pair. Never raises on LLM trouble: sets `llm_error` instead."""
    text_a, text_b = market_a.rules_text, market_b.rules_text
    sha_a, sha_b = rules_sha256(text_a), rules_sha256(text_b)
    model_name = model or (llm.model if llm is not None else "none")
    precheck, hard = settlement_source_precheck(
        market_a.settlement_sources,
        text_a,
        text_b,
        market_b.rules_parts.get("resolution_source", ""),
    )
    flags = injection.scan_pair(text_a, text_b)

    def result(
        findings, tier2, quote_failed=False, llm_sha="", llm_error=None, dec: DecisionResult | None = None
    ) -> RulesCheckResult:
        dec = dec or DecisionResult()
        label = derive_label(findings, hard)
        return RulesCheckResult(
            pair_id=pair_id,
            label=label,
            ambiguous=label == PayoffLabel.AMBIGUOUS,
            quote_gate_failed=quote_failed,
            findings=findings,
            tier2=tier2,
            injection_flags=flags,
            settlement_source_precheck=precheck,
            settlement_source_hard_conflict=hard,
            rules_sha256_a=sha_a,
            rules_sha256_b=sha_b,
            model=model_name,
            prompt_version=PROMPT_VERSION,
            llm_output_sha256=llm_sha,
            llm_error=llm_error,
            decision_equiv_prob=dec.equiv_prob,
            decision_injection_prob=dec.injection_prob,
            decision_model=dec.model,
            contract_terms_url=market_a.contract_terms_url,
            checked_at=now or datetime.now(timezone.utc),
        )

    # Regex hit: never send the text to the model. Router row 6 blocks on the flags.
    if flags:
        return result([], [])

    if cache is not None:
        cache.use_fixtures = cache.use_fixtures and mode == Mode.REPLAY
    cached = cache.get(pair_id, sha_a, sha_b, model_name, PROMPT_VERSION) if cache else None
    out: LLMRulesOutput | None = cached[0] if cached else None
    prompt = build_prompt(text_a, text_b, precheck)

    if out is None:
        if llm is None:
            return result([], [], llm_error="LLM_ERROR: no cached verdict and no LLM available")
        try:
            out = _extract_with_retry(llm, prompt)
        except LLMError as exc:
            return result([], [], llm_error=f"LLM_ERROR: {exc}")

    findings, failures = gate_tier1(_to_findings(out), text_a, text_b)
    if failures and not cached and llm is not None:
        # One quote-repair attempt. A failed repair call keeps the original (blocked) output.
        try:
            repaired = llm.extract(build_repair_prompt(prompt, out.model_dump_json(), failures))
            out = repaired
            findings, failures = gate_tier1(_to_findings(out), text_a, text_b)
        except LLMError:
            pass

    if out.injection_suspected:
        flags.append(injection.LLM_FLAG)
    tier2 = gate_tier2(_to_tier2(out), text_a, text_b)

    # SPEC §16: Decision-1 runs after a fresh extraction in live mode (or an explicit
    # `live_llm` replay over a captured snapshot); plain replay reads the probabilities cached
    # beside the verdict. The gate itself never raises.
    dec = DecisionResult()
    if cached:
        try:
            dec = DecisionResult.model_validate(cached[1].get("decision") or {})
        except ValueError:
            dec = DecisionResult()
    elif decision is not None and (mode == Mode.LIVE or live_llm):
        dec = decision.decide(text_a, text_b)
    if dec.injection_prob is not None and dec.injection_prob > DECISION_INJECTION_MAX:
        flags.append(injection.DECISION_FLAG)

    if cache is not None and not cached and not failures:
        cache.put(pair_id, sha_a, sha_b, model_name, PROMPT_VERSION, out, decision=dec)
    return result(
        findings, tier2, quote_failed=bool(failures), llm_sha=output_sha256(out), dec=dec
    )


def rules_unchanged(rules: RulesCheckResult, market_a: VenueMarket, market_b: VenueMarket) -> bool:
    """Fingerprint check before any fill; False -> BLOCK: RULES_CHANGED."""
    return (
        rules_sha256(market_a.rules_text) == rules.rules_sha256_a
        and rules_sha256(market_b.rules_text) == rules.rules_sha256_b
    )
