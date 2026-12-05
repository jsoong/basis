"""Basis dashboard: one master-detail workspace, three tabs (SPEC §12). Paper trades only.

Run: `.venv\\Scripts\\python.exe -m streamlit run app/Home.py`
"""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from basis import config, dashboard as dash  # noqa: E402
from basis.ledger.store import get_store  # noqa: E402
from basis.models import Mode, PayoffLabel, Relation, Route  # noqa: E402
from basis.pipeline import current_gate, kill_switch_active, set_kill_switch  # noqa: E402
from basis.risk.gate import BREAK_EVEN_RATE  # noqa: E402
from basis.review import queue as rq  # noqa: E402
from basis.review.precedents import PrecedentMemory, query_for  # noqa: E402
from basis.routing.router import RouterConfig  # noqa: E402

st.set_page_config(page_title="Basis — paper-traded cross-venue arbitrage", layout="wide")

BANNER = {"red": "#b91c1c", "amber": "#b45309", "green": "#15803d", "gray": "#4b5563"}
ROUTE_HEX = {Route.AUTO: "#15803d", Route.ESCALATE: "#b45309", Route.BLOCK: "#b91c1c"}


@st.cache_data(show_spinner=False)
def _suite() -> tuple[list[dict], int, bool]:
    return dash.suite_table()


@st.cache_resource
def _store():
    return get_store(config.get_settings())


def banner(color: str, text: str) -> None:
    st.markdown(
        f'<div style="background:{BANNER[color]};color:#fff;padding:10px 16px;border-radius:6px;'
        f'font-weight:700;font-size:1.1rem;margin-bottom:8px">{html.escape(text)}</div>',
        unsafe_allow_html=True,
    )


def rules_box(title: str, body_html: str) -> None:
    st.markdown(
        f"**{html.escape(title)}**"
        f'<div style="border:1px solid #9ca3af;border-radius:6px;padding:10px;max-height:340px;'
        f'overflow-y:auto;font-size:0.95rem;line-height:1.45">{body_html}</div>',
        unsafe_allow_html=True,
    )


def waterfall_chart(p, height: int = 260):
    wf = pd.DataFrame(dash.waterfall_rows(p))
    return (
        alt.Chart(wf).mark_bar(size=46).encode(
            x=alt.X("step:N", sort=alt.SortField("order"), title=None, axis=alt.Axis(labelAngle=0, labelFontSize=13)),
            y=alt.Y("start:Q", title="$ (total for the trade)"), y2="end:Q",
            color=alt.Color("kind:N", legend=None, scale=alt.Scale(
                domain=["gain", "cost", "net", "loss"], range=["#2563eb", "#b91c1c", "#15803d", "#7f1d1d"])),
            tooltip=["step", alt.Tooltip("amount:Q", format="+.6f")],
        ).properties(height=height)
    )


settings = config.get_settings()
store = _store()
ss = st.session_state

# --- Sidebar ----------------------------------------------------------------------------------
with st.sidebar:
    st.title("Basis")
    st.caption("Evidence-gated, paper-traded. No orders are ever placed.")
    mode_name = st.radio("Mode", ["Replay", "Live"], index=0 if settings.basis_mode == Mode.REPLAY else 1,
                         horizontal=True, key="mode")
    mode = Mode.REPLAY if mode_name == "Replay" else Mode.LIVE
    choices = dash.snapshot_choices()
    choice = st.selectbox("Snapshot", choices, index=0, key="snapshot", disabled=mode == Mode.LIVE)
    if mode == Mode.REPLAY and choice == dash.DEMO_LABEL and len(choices) == 1:
        st.caption("No captured snapshot yet (`python -m basis.cli capture`); only the synthetic demo is available.")

    if st.button("Run Cycle", type="primary", width="stretch", key="run_cycle"):
        try:
            ss["view"] = dash.view_from_result(dash.run(choice, mode, store), store)
            ss.pop("error", None)
        except FileNotFoundError as exc:
            ss["error"] = f"Cannot run: {exc}"
        except Exception as exc:  # noqa: BLE001 - surface, never crash the dashboard
            ss["error"] = f"Cycle failed: {type(exc).__name__}: {exc}"

    kill_now = kill_switch_active(settings)
    kill = st.toggle("Kill Switch", value=kill_now, key="kill_switch")
    if kill != kill_now:
        set_kill_switch(kill)
        if not kill and kill_switch_active(settings):
            st.caption("KILL_SWITCH is also set in the environment; it stays active.")
    if kill_switch_active(settings):
        st.error("KILL SWITCH ACTIVE — every pair routes BLOCK")

    gate = current_gate(store)
    st.markdown(f"**Autonomy gate**  \n`{dash.gate_pill(gate)}`")
    ok, chain = dash.chain_text(store)
    (st.success if ok else st.error)(chain)
    for badge in dash.backend_badges(settings, store):
        st.caption(badge)
    allow = sorted(settings.auto_series_allowlist_set)
    st.caption("AUTO allowlist: " + (", ".join(allow) if allow else "(empty — fail-closed)"))
    if store.backend == "JSONL" and st.button("Archive ledger & start fresh", key="archive"):
        dest = dash.archive_ledger(store)
        ss.pop("view", None)
        ss["archived"] = str(dest) if dest else "nothing to archive"
        st.rerun()
    if ss.get("archived"):
        st.caption(f"Archived: {ss['archived']}")

if "view" not in ss:
    ss["view"] = dash.load_last(store)
view: dash.View | None = ss["view"]

# --- Provenance banner ------------------------------------------------------------------------
banner(*dash.provenance(view))
if ss.get("error"):
    st.error(ss["error"])

tab_work, tab_review, tab_ledger = st.tabs(
    ["Workspace", "Review Queue & Precedents", "Ledger, Autonomy Gate & Eval"]
)

# --- Tab 1: Workspace (Beats 1 & 2) -----------------------------------------------------------
with tab_work:
    if view is None or not view.decisions:
        st.info("No decisions yet. Press **Run Cycle** in the sidebar.")
    else:
        ordered = dash.sort_decisions(view.decisions)
        left, right = st.columns([1, 2.4], gap="large")
        with left:
            st.subheader("Opportunity board")
            st.caption(f"Snapshot `{view.snapshot_id}` · sorted AUTO → ESCALATE → BLOCK")
            idx = st.radio("Pairs", range(len(ordered)), format_func=lambda i: dash.board_label(ordered[i]),
                           key="board", label_visibility="collapsed")
        d = ordered[idx or 0]
        pair = view.pairs.get(d.pair_id)
        p = d.pricing
        with right:
            st.markdown(
                f'<span style="background:{ROUTE_HEX[d.route]};color:#fff;padding:4px 12px;border-radius:6px;'
                f'font-weight:800;font-size:1.3rem">{d.route.value}</span>'
                f'&nbsp;&nbsp;<span style="font-size:1.15rem;font-weight:600">{html.escape(", ".join(d.reasons))}</span>',
                unsafe_allow_html=True,
            )
            st.caption(f"{d.pair_id} · decision `{d.decision_id}` · model `{d.rules.model}`"
                       + (" · SYNTHETIC" if d.synthetic else ""))
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Payoff label", d.rules.label.value)
            m2.metric("Net profit", f"${p.net_profit_total:.4f}" if p else "unpriced")
            m3.metric("Contracts", f"{p.contracts}" if p else "—")
            m4.metric("Decision-1 Calibrated Equiv Prob", dash.decision_badge(d.rules.decision_equiv_prob),
                      help="Gemini Decision 1 runs after a fresh live extraction only; n/a in replay.")

            if d.rules.llm_error:
                st.error(d.rules.llm_error)
                if st.button("Retry", key=f"retry_{d.decision_id}"):
                    try:
                        ss["view"] = dash.merge(view, dash.run(view.snapshot_id if view.mode == Mode.REPLAY else None,
                                                               view.mode, store, pair_id=d.pair_id))
                    except Exception as exc:  # noqa: BLE001
                        ss["error"] = f"Retry failed: {type(exc).__name__}: {exc}"
                    st.rerun()
            if d.rules.injection_flags:
                st.error("Injection flags: " + ", ".join(d.rules.injection_flags))
            if d.rules.quote_gate_failed:
                st.error("Quote gate failed: at least one Tier 1 quote is not verbatim in its own rulebook.")
            if d.caps_applied.get("data_error"):
                st.error(f"Data missing: {d.caps_applied['data_error']}")

            st.markdown("#### Rulebooks (verified quotes highlighted)")
            if pair is None:
                st.caption("Rule text is not available for this decision (data missing, or a past live cycle).")
            else:
                ca, cb = st.columns(2)
                with ca:
                    rules_box(f"Kalshi · {pair.market_a.market_id}",
                              dash.highlight_rules(pair.market_a.rules_text, dash.quotes_for(d, "a")))
                    st.caption(f"sha256 `{d.rules.rules_sha256_a[:16]}…`")
                with cb:
                    rules_box(f"Polymarket · {pair.market_b.market_id}",
                              dash.highlight_rules(pair.market_b.rules_text, dash.quotes_for(d, "b")))
                    st.caption(f"sha256 `{d.rules.rules_sha256_b[:16]}…`")

            st.markdown("#### Tier 1 — payoff-defining dimensions")
            rows = dash.tier1_rows(d)
            if rows:
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            else:
                st.caption("No Tier 1 findings (the rules check did not complete).")
            if d.rules.settlement_source_precheck:
                st.caption(f"Settlement-source pre-check: {d.rules.settlement_source_precheck}")

            with st.container(border=True):
                st.markdown("**Tier 2 — tail-risk disclosures**")
                for t in d.rules.tier2:
                    st.markdown(f"- `{t.topic}` · severity **{t.severity}** · differs: {t.differs} — {t.summary}")
                if not d.rules.tier2:
                    st.caption("None recorded.")
                url = d.rules.contract_terms_url or "(no URL published)"
                st.markdown(f"`contract_terms_pdf: {d.rules.contract_terms_pdf}` — {url}")

            st.markdown("#### Economics")
            if p is not None and p.yes_fill is not None and p.no_fill is not None:
                st.altair_chart(waterfall_chart(p), width="stretch")
                e1, e2, e3, e4 = st.columns(4)
                e1.metric("Structure", p.structure)
                e2.metric("Capital", f"${p.capital_required:.4f}")
                e3.metric("Fees", f"${p.fees_total:.4f}")
                e4.metric("Stressed edge @ %s" % p.stress_contracts,
                          f"{p.stressed_edge:+.6f}" if p.stressed_edge is not None else "unfillable")
                st.caption(
                    f"YES leg: {p.yes_fill.venue.value} {p.yes_fill.contracts} @ VWAP {p.yes_fill.vwap:.4f} · "
                    f"NO leg: {p.no_fill.venue.value} {p.no_fill.contracts} @ VWAP {p.no_fill.vwap:.4f} · "
                    f"carry ${p.carry_total:.6f} over {p.days_to_resolution:.2f} d · fee sources: {', '.join(p.fee_sources) or '—'}"
                )
                if p.failures:
                    st.warning("Pricing failures: " + ", ".join(p.failures))
            elif pair is not None:
                st.caption("Not priced. Apparent top-of-book gaps, before fees and before the rules check:")
                st.dataframe(pd.DataFrame(dash.top_of_book_rows(pair)), hide_index=True, width="stretch")
                if d.rules.label == PayoffLabel.INCOMPARABLE:
                    st.markdown("> *The gap is the price of the rules disagreeing.*")
            else:
                st.caption("Not priced.")

            subset = dash.subset_payoff_rows(d.rules.label, pair)
            if subset:
                st.markdown("#### Subset payoff table")
                st.dataframe(pd.DataFrame(subset), hide_index=True, width="stretch")
                if p is not None and p.trap_gap is not None and p.trap_gap > 0:
                    st.warning(f"Subset trap: the reverse structure shows a {p.trap_gap:+.4f} gap but can pay $0.")

            receipt = dash.receipt_for(store, d.decision_id)
            with st.expander("Receipt (JSON) + SHA-256"):
                if receipt is None:
                    st.caption("No receipt found in the ledger for this decision.")
                else:
                    st.code(f"seq {receipt['seq']} · sha256 {receipt['hash']}\nprev   {receipt['prev_hash']}")
                    st.json(receipt, expanded=False)
            if receipt is not None:
                st.caption(f"Receipt #{receipt['seq']} · `{receipt['hash']}`")

# --- Tab 2: Review Queue & Precedents (Beat 3) ------------------------------------------------
with tab_review:
    pending = store.find("review_queue", status="PENDING")
    st.subheader(f"Pending escalations ({len(pending)})")
    if not pending:
        st.info("Nothing is waiting for review.")
    else:
        ridx = st.radio(
            "Review items", range(len(pending)), key="review_pick", label_visibility="collapsed",
            format_func=lambda i: f"{pending[i]['pair_id']} · {', '.join(pending[i].get('reasons') or [])}"
                                  + (" · SYNTHETIC" if pending[i].get("synthetic") else ""),
        )
        item = pending[ridx or 0]
        rid = item["review_id"]
        try:
            rd = rq.load_decision(store, item["decision_id"])
        except (rq.ReviewError, ValueError) as exc:
            rd = None
            st.error(f"Cannot load the decision for this review item: {exc}")
        if rd is not None:
            in_view = view is not None and any(x.decision_id == rd.decision_id for x in view.decisions)
            rpair = view.pairs.get(rd.pair_id) if in_view else None
            rp = rd.pricing
            r1, r2, r3, r4 = st.columns(4)
            r1.metric("Verifier label", rd.rules.label.value)
            r2.metric("Decision-1 Calibrated Equiv Prob", dash.decision_badge(rd.rules.decision_equiv_prob))
            r3.metric("Net profit", f"${rp.net_profit_total:.4f}" if rp else "unpriced")
            r4.metric("Contracts", f"{rp.contracts}" if rp else "—")
            st.caption(f"review `{rid}` · decision `{rd.decision_id}` · {', '.join(rd.reasons)}"
                       + (" · SYNTHETIC" if rd.synthetic else ""))

            if rpair is None:
                st.warning("This escalation is from an earlier cycle: its rulebooks are not loaded, so it can be "
                           "rejected but not approved. Run the cycle again to review a fresh one.")
            else:
                qa, qb = st.columns(2)
                with qa:
                    rules_box(f"Kalshi · {rpair.market_a.market_id}",
                              dash.highlight_rules(rpair.market_a.rules_text, dash.quotes_for(rd, "a")))
                with qb:
                    rules_box(f"Polymarket · {rpair.market_b.market_id}",
                              dash.highlight_rules(rpair.market_b.rules_text, dash.quotes_for(rd, "b")))
            t1 = dash.tier1_rows(rd)
            if t1:
                st.dataframe(pd.DataFrame(t1), hide_index=True, width="stretch")
            for t in rd.rules.tier2:
                st.caption(f"Tier 2 · `{t.topic}` · severity {t.severity} · differs: {t.differs} — {t.summary}")
            st.caption(f"`contract_terms_pdf: {rd.rules.contract_terms_pdf}`")
            wcol, pcol = st.columns([1, 1])
            with wcol:
                if rp is not None and rp.yes_fill is not None and rp.no_fill is not None:
                    st.altair_chart(waterfall_chart(rp, height=200), width="stretch")
            with pcol:
                rsub = dash.subset_payoff_rows(rd.rules.label, rpair)
                if rsub:
                    st.dataframe(pd.DataFrame(rsub), hide_index=True, width="stretch")
                    st.warning("Subset trap: only the SAFE structure is priced. The reverse structure can pay $0.")

            st.markdown("**Recalled precedents**")
            memory = PrecedentMemory(store, settings)
            category = rpair.seed.category if rpair is not None else ""
            recall = memory.recall(query_for(
                rd, rpair.market_a.title if rpair else "", rpair.market_b.title if rpair else "", category))
            if not recall.precedents:
                st.caption("No similar precedent recorded yet.")
            for prec_row, score in zip(recall.precedents, recall.scores):
                sim = f"Jaccard {score:.2f}" if score is not None else "Cognee"
                st.markdown(
                    f"- `{prec_row.precedent_id}` · **{prec_row.human_label.value}** · {prec_row.pair_id} · "
                    f"{sim} — {html.escape(prec_row.key_difference)}"
                )
            st.caption(f"Recall backend: {recall.backend}")

            st.markdown("**Verdict**")
            unclear = rq.unclear_dimensions(rd.rules)
            resolved = {}
            if unclear:
                st.caption("Resolve every UNCLEAR dimension; the label is re-derived by the same pure function "
                           "the verifier uses.")
                opts = ["UNCLEAR"] + [r.value for r in rq.RESOLVABLE]
                for dim, col in zip(unclear, st.columns(len(unclear))):
                    pick = col.selectbox(dim, opts, index=0, key=f"resolve_{rid}_{dim}")
                    if pick != "UNCLEAR":
                        resolved[dim] = Relation(pick)
            eff = rq.effective_label(rd.rules, resolved)
            blockers = rq.approval_blockers(rd, eff)
            if rpair is None:
                blockers.append("rulebooks not loaded (earlier cycle)")
            st.markdown(f"Label after review: **{eff.value}**")
            if blockers:
                st.caption("Approve is disabled: " + "; ".join(blockers))
            note = st.text_input("Reviewer note", key=f"note_{rid}")
            keydiff = st.text_input("Key difference (saved to the precedent)", key=f"keydiff_{rid}",
                                    placeholder=rq.default_key_difference(rd))
            b1, b2 = st.columns(2)
            action = None
            if b1.button("Approve & paper-trade", type="primary", key=f"approve_{rid}", disabled=bool(blockers),
                         width="stretch"):
                action = "approve"
            if b2.button("Reject", key=f"reject_{rid}", width="stretch"):
                action = "reject"
            if action:
                try:
                    out = rq.submit(
                        store, rid, action, router_config=RouterConfig.from_settings(settings),
                        kill_switch=kill_switch_active(settings),
                        market_a=rpair.market_a if rpair else None, market_b=rpair.market_b if rpair else None,
                        resolved_dimensions=resolved, note=note, key_difference=keydiff, category=category,
                        memory=memory,
                    )
                    ss["review_msg"] = ("ok", (
                        f"{out.item.status}: {rd.pair_id} as {out.label.value} · precedent {out.precedent.precedent_id} "
                        f"({out.memory_backend}) · receipt #{out.receipt['seq']} {out.receipt['hash'][:16]}…"
                        + (f" · paper trade {out.trade.trade_id}, {out.trade.contracts} contracts" if out.trade else "")
                    ))
                except rq.ReviewError as exc:
                    ss["review_msg"] = ("error", str(exc))
                st.rerun()
    if ss.get("review_msg"):
        kind, msg = ss["review_msg"]
        (st.success if kind == "ok" else st.error)(msg)

    st.subheader("Precedent memory")
    all_prec = store.find("precedents")
    if all_prec:
        st.dataframe(pd.DataFrame([
            {"precedent": r["precedent_id"], "pair": r["pair_id"], "label": r["human_label"],
             "key difference": r["key_difference"]} for r in reversed(all_prec)
        ]), hide_index=True, width="stretch")
    else:
        st.caption("No precedents recorded yet.")

# --- Tab 3: Ledger, Autonomy Gate & Eval ------------------------------------------------------
with tab_ledger:
    st.subheader("Open paper trades")
    trades = dash.trade_rows(store)
    if trades:
        st.dataframe(pd.DataFrame(trades), hide_index=True, width="stretch")
    else:
        st.caption("No open paper trades.")

    st.subheader("Exposure vs caps")
    exp = pd.DataFrame(dash.exposure_rows(store))
    exp["label"] = exp["scope"] + ": " + exp["name"]
    bars = alt.Chart(exp).mark_bar(color="#2563eb").encode(
        y=alt.Y("label:N", title=None, sort=None), x=alt.X("open:Q", title="open notional ($)"),
        tooltip=["label", "open", "cap"])
    ticks = alt.Chart(exp).mark_tick(color="#b91c1c", thickness=3, size=22).encode(y=alt.Y("label:N", sort=None), x="cap:Q")
    st.altair_chart(bars + ticks, width="stretch")
    st.caption("Red tick = base cap (per event $%s, per venue $%s) before Tier 2 and stage multipliers."
               % (config.EVENT_MAX_NOTIONAL, config.VENUE_MAX_NOTIONAL))

    if st.button("Verify Hash Chain", key="verify_chain"):
        ok2, text2 = dash.chain_text(store)
        (st.success if ok2 else st.error)(text2)

    st.subheader("Autonomy gate — Clopper-Pearson 95% upper bound")
    st.markdown(f"`{dash.gate_pill(gate)}`")
    curve = pd.DataFrame(dash.cp_curve())
    line = alt.Chart(curve).mark_line(color="#2563eb").encode(
        x=alt.X("n:Q", title="clean audited AUTO decisions (k = 0 false equivalences)"),
        y=alt.Y("upper_bound_95:Q", title="95% upper bound on false-equivalence rate", axis=alt.Axis(format="%")),
        tooltip=["n", alt.Tooltip("upper_bound_95:Q", format=".2%")])
    rule = alt.Chart(pd.DataFrame({"y": [BREAK_EVEN_RATE]})).mark_rule(color="#b91c1c", strokeDash=[6, 4]).encode(y="y:Q")
    st.altair_chart((line + rule).properties(height=280), width="stretch")
    st.caption(
        "Illustrative curve. The bound only drops below the 3% break-even at n = 99 clean audits, and the gate "
        "opens only on an IID_RANDOM sample of AUTO decisions. Correlated games sharing one rule template are "
        "not independent trials."
    )

    st.subheader("Regression & Safety Suite")
    suite_rows, suite_auto, suite_ok = _suite()
    (st.success if suite_ok else st.error)(
        f"AUTO false-equivalence count: {suite_auto} | {sum(r['Pass'] == 'PASS' for r in suite_rows)}"
        f"/{len(suite_rows)} cases held | regression cases routed AUTO: "
        f"{sum(r['Kind'] == 'REGRESSION' and r['Got'].startswith('AUTO') for r in suite_rows)}/5"
    )
    st.dataframe(pd.DataFrame(suite_rows), hide_index=True, width="stretch")
    st.caption(
        "SYNTHETIC: the 5 known-divergence cases are paraphrased rulebooks with invented books and scripted "
        "(mock-llm) verdicts, not venue text or Gemini output; S1a/S1b/S2 are scripted safety tests. Each case "
        "is replayed through the real pipeline with the kill switch off and its series allowlisted, into a "
        "throwaway ledger. Same table: `python -m basis.cli regress`."
    )
