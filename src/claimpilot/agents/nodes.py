"""Graph nodes. LLM agents gather and judge; the `decide` node is plain code.

Guardrails in this file (good to talk about in interviews):
- Supervisor output is validated: required specialists can't be skipped, finished ones can't
  repeat, estimate waits for fraud (it needs the duplicate flag), and rounds are capped.
- Coverage citations are checked against what the search tool actually returned (grounding).
- Fraud agent can escalate but never clear a claim the scoring tool flagged.
- Estimate payout always comes from the rules engine, never from the LLM.
- A failed specialist doesn't crash the claim: it's recorded and forces human review.
"""
from __future__ import annotations

import functools
import json
import logging
import time
from dataclasses import dataclass, field

from .. import audit
from .. import repository as repo
from ..config import settings
from ..domain import rules
from ..domain.models import Claim, Decision, Policy, Vehicle, VehicleUse
from ..estimate.checker import EstimateReport
from ..estimate.checker import check_estimate as run_estimate_check
from ..fraud.scorer import score_claim
from ..llm import get_chat_model, model_name
from ..tools import COVERAGE_TOOLS, ESTIMATE_TOOLS, FRAUD_TOOLS
from . import prompts
from .schemas import CoverageResult, EstimateReview, FraudReview, IntakeResult, SupervisorPlan
from .tool_loop import AgentTrace, run_tool_agent, structured_call

log = logging.getLogger("claimpilot.nodes")
WORKERS = ("coverage", "fraud", "estimate")
LOW_CONFIDENCE = 0.7
COVERAGE_DENIAL_CODES = {rules.R_NO_COLLISION, rules.R_NO_COMPREHENSIVE, rules.R_EXCLUDED_USE,
                         rules.R_OUTSIDE_PERIOD, rules.R_POLICY_CANCELLED, rules.R_LATE_REPORT,
                         rules.R_THEFT_NO_POLICE}


@dataclass
class NodeOut:
    update: dict
    output: dict
    reasoning: str
    trace: AgentTrace | None = None
    input: dict = field(default_factory=dict)


def traced(agent: str):
    """Persist each node's result to the audit trail; turn worker failures into recorded errors."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(state: dict) -> dict:
            start = time.perf_counter()
            try:
                out: NodeOut = fn(state)
            except Exception as e:
                if agent not in WORKERS:
                    raise
                log.exception("worker %s failed on %s", agent, state.get("claim_id"))
                err = {"agent": agent, "error": f"{type(e).__name__}: {e}"}
                audit.record_step(state["run_id"], agent, input={}, output=err, reasoning="worker failed",
                                  model=model_name(), latency_ms=int((time.perf_counter() - start) * 1000))
                return {"errors": [err], "completed": [agent]}
            t = out.trace
            audit.record_step(
                state["run_id"], agent, input=out.input, output=out.output, reasoning=out.reasoning,
                model=model_name() if t else "code",
                prompt_tokens=t.usage.prompt_tokens if t else 0,
                completion_tokens=t.usage.completion_tokens if t else 0,
                latency_ms=int((time.perf_counter() - start) * 1000),
                tool_calls=t.tool_calls if t else None)
            return out.update
        return wrapper
    return deco


def _facts(state: dict) -> str:
    c, p, v = state["claim"], state["policy"], state["vehicle"]
    return (f"claim_id: {c['claim_id']}\nincident_type: {c['incident_type']}\n"
            f"incident_date: {c['incident_date']}\nreported_date: {c['reported_date']}\n"
            f"police_report: {c['police_report']}\nclaimed_amount: {c['claimed_amount']}\n"
            f"rental_days: {c['rental_days']}\n"
            f"plan_code: {p['plan_code']}\npolicy_status: {p['status']}\n"
            f"policy_period: {p['effective_date']} to {p['expiration_date']}"
            f"{' (cancelled ' + str(p['cancelled_date']) + ')' if p.get('cancelled_date') else ''}\n"
            f"collision_deductible: {p['collision_deductible']}\n"
            f"comprehensive_deductible: {p['comprehensive_deductible']}\n"
            f"rental_daily_limit: {p['rental_daily_limit']}\n"
            f"vehicle: {v['year']} {v['make']} {v['model']}, market value {v['market_value']}")


# ---------------------------------------------------------------- intake

@traced("intake")
def intake(state: dict) -> NodeOut:
    claim = repo.get_claim(state["claim_id"])
    policy = repo.get_policy(claim.policy_number)
    vehicle = repo.get_vehicle(policy.vin)
    audit.set_claim_status(claim.claim_id, "in_review")

    # Data minimization: the LLM sees the description and incident facts, never name/email/DOB.
    user = (f"incident_type: {claim.incident_type.value}\nincident_date: {claim.incident_date}\n"
            f"police_report: {claim.police_report}\n\nCustomer description:\n\"\"\"{claim.description}\"\"\"")
    trace = AgentTrace()
    result = structured_call(get_chat_model("intake"), IntakeResult,
                             [("system", prompts.INTAKE), ("human", user)], trace)
    return NodeOut(
        update={"claim": claim.model_dump(mode="json"), "policy": policy.model_dump(mode="json"),
                "vehicle": vehicle.model_dump(mode="json"), "intake": result.model_dump(mode="json")},
        output=result.model_dump(mode="json"),
        reasoning=f"vehicle use '{result.vehicle_use.value}' ({result.confidence:.0%}): {result.vehicle_use_evidence}",
        trace=trace, input={"description": claim.description})


# ---------------------------------------------------------------- supervisor

def _required(state: dict) -> set[str]:
    req = {"coverage", "fraud"}
    cov = state.get("coverage")
    if not (cov and cov.get("covered") is False):
        req.add("estimate")
    return req


def _default_plan(done: set[str]) -> list[str]:
    if not {"coverage", "fraud"} <= done:
        return [w for w in ("coverage", "fraud") if w not in done]
    return ["estimate"] if "estimate" not in done else []


def _validate(plan: list[str], state: dict, done: set[str]) -> tuple[list[str], list[str]]:
    notes = []
    nxt = [w for w in dict.fromkeys(plan) if w in WORKERS and w not in done]
    if len(nxt) < len(plan):
        notes.append("dropped repeated/unknown workers")
    if "estimate" in nxt and "fraud" not in done:
        nxt.remove("estimate")
        notes.append("deferred estimate until fraud finishes (needs duplicate flag)")
        if "fraud" not in nxt:
            nxt.append("fraud")
    missing = _required(state) - done
    if not nxt and missing:
        nxt = _default_plan(done) or sorted(missing)
        notes.append(f"required work missing: {sorted(missing)}")
    return nxt, notes


@traced("supervisor")
def supervisor(state: dict) -> NodeOut:
    done = set(state.get("completed", []))
    rounds = state.get("supervisor_rounds", 0)
    trace = None
    if rounds >= settings.max_supervisor_rounds:
        nxt, rationale, source, notes = [], "round limit reached", "guardrail", []
    else:
        status = {w: ("done" if w in done else "pending") for w in WORKERS}
        cov = state.get("coverage")
        user = (f"{_facts(state)}\n\nIntake: {json.dumps(state.get('intake'))}\n"
                f"Specialist status: {json.dumps(status)}\n"
                f"Coverage result: {json.dumps(cov) if cov else 'not yet'}\n"
                f"Errors so far: {json.dumps(state.get('errors', []))}")
        try:
            trace = AgentTrace()
            plan = structured_call(get_chat_model("supervisor"), SupervisorPlan,
                                   [("system", prompts.SUPERVISOR), ("human", user)], trace)
            proposed, rationale, source = ([] if plan.done else list(plan.next_workers)), plan.rationale, "llm"
        except Exception as e:  # noqa: BLE001 - fall back to a safe fixed plan
            log.warning("supervisor LLM failed, using default plan: %s", e)
            proposed, rationale, source = _default_plan(done), f"fallback plan ({type(e).__name__})", "fallback"
        nxt, notes = _validate(proposed, state, done)
    entry = {"round": rounds + 1, "next": nxt, "rationale": rationale, "source": source, "guardrails": notes}
    return NodeOut(update={"next_workers": nxt, "supervisor_rounds": rounds + 1, "plan_history": [entry]},
                   output=entry, reasoning=rationale + (f" | guardrails: {'; '.join(notes)}" if notes else ""),
                   trace=trace)


def route(state: dict):
    from langgraph.types import Send
    nxt = state.get("next_workers") or []
    return [Send(w, state) for w in nxt] if nxt else "decide"


# ---------------------------------------------------------------- workers

@traced("coverage")
def coverage(state: dict) -> NodeOut:
    user = (f"{_facts(state)}\nvehicle_use (from intake): {state['intake']['vehicle_use']}\n"
            f"incident summary: {state['intake']['incident_summary']}")
    result, trace = run_tool_agent(get_chat_model("coverage"), COVERAGE_TOOLS, prompts.COVERAGE, user,
                                   CoverageResult, settings.max_tool_iterations)
    retrieved = {p["citation"] for r in trace.results_of("search_policy_wording") for p in r.get("passages", [])}
    ungrounded = [c for c in result.citations if c not in retrieved]
    result.citations = [c for c in result.citations if c in retrieved]
    out = result.model_dump(mode="json") | {"ungrounded_citations": ungrounded}
    return NodeOut(update={"coverage": out, "completed": ["coverage"]}, output=out,
                   reasoning=result.explanation, trace=trace)


@traced("fraud")
def fraud(state: dict) -> NodeOut:
    user = f"{_facts(state)}\nintake red flags: {state['intake'].get('red_flags', [])}"
    review, trace = run_tool_agent(get_chat_model("fraud"), FRAUD_TOOLS, prompts.FRAUD, user,
                                   FraudReview, settings.max_tool_iterations)
    scored = trace.results_of("score_fraud")
    assessment = scored[-1] if scored else score_claim(state["claim_id"]).model_dump(mode="json")  # mandatory
    flagged = review.flagged or bool(assessment["flagged"])          # escalate only, never clear
    out = review.model_dump(mode="json") | {"flagged": flagged, "assessment": assessment,
                                            "tool_called_by_agent": bool(scored)}
    return NodeOut(update={"fraud": out, "completed": ["fraud"]}, output=out, reasoning=review.notes, trace=trace)


@traced("estimate")
def estimate(state: dict) -> NodeOut:
    use = state["intake"]["vehicle_use"]
    dup = bool(state.get("fraud", {}).get("assessment", {}).get("duplicate_of"))
    user = f"{_facts(state)}\nvehicle_use: {use}\nis_duplicate: {str(dup).lower()}"
    review, trace = run_tool_agent(get_chat_model("estimate"), ESTIMATE_TOOLS, prompts.ESTIMATE, user,
                                   EstimateReview, settings.max_tool_iterations)
    # Use the tool result only if the agent passed the right arguments; otherwise compute it ourselves.
    good = [t.result for t in trace.tool_calls if t.tool_name == "check_estimate" and t.success
            and t.arguments.get("vehicle_use") == use and bool(t.arguments.get("is_duplicate", False)) == dup]
    report = good[-1] if good else run_estimate_check(state["claim_id"], VehicleUse(use), dup).model_dump(mode="json")
    out = review.model_dump(mode="json") | {"report": report, "tool_called_correctly": bool(good)}
    return NodeOut(update={"estimate": out, "completed": ["estimate"]}, output=out, reasoning=review.notes,
                   trace=trace)


# ---------------------------------------------------------------- decide (deterministic)

@traced("decide")
def decide(state: dict) -> NodeOut:
    claim, policy, vehicle = Claim(**state["claim"]), Policy(**state["policy"]), Vehicle(**state["vehicle"])
    intake_r = IntakeResult(**state["intake"])
    cov, frd, est = state.get("coverage"), state.get("fraud"), state.get("estimate")
    dup = bool(frd and frd["assessment"].get("duplicate_of"))

    result = rules.evaluate_claim(claim, policy, vehicle, intake_r.vehicle_use, is_duplicate=dup)
    review = rules.needs_human_review(result, claim, policy, fraud_flagged=bool(frd and frd["flagged"]))

    done = set(state.get("completed", []))
    for w in sorted(_required(state) - done):
        review.append(f"{w} analysis missing")
    for e in state.get("errors", []):
        review.append(f"{e['agent']} agent error")
    if frd is None:
        review.append("fraud check did not run")
    if intake_r.confidence < LOW_CONFIDENCE:
        review.append(f"low confidence on vehicle use ({intake_r.confidence:.0%})")
    if cov:
        rules_says_not_covered = bool(set(result.reasons) & COVERAGE_DENIAL_CODES)
        neutral = {rules.R_BELOW_DEDUCTIBLE, rules.R_DUPLICATE} & set(result.reasons)
        if not neutral and cov["covered"] == rules_says_not_covered:
            review.append("coverage agent disagrees with rules engine")
        if cov.get("ungrounded_citations"):
            review.append("coverage agent cited text it did not retrieve")
    if est and EstimateReport(**est["report"]).has_errors:
        review.append("estimate has errors")

    review = list(dict.fromkeys(review))
    status = "awaiting_approval" if review else ("approved" if result.decision == Decision.APPROVE else "denied")
    audit.set_claim_status(claim.claim_id, status)
    out = {"decision": result.decision.value, "payout": str(result.payout),
           "deductible_applied": str(result.deductible_applied), "rule_reasons": result.reasons,
           "total_loss": result.total_loss, "needs_review": bool(review), "review_reasons": review,
           "status": status}
    return NodeOut(update={"decision": out}, output=out,
                   reasoning=f"{result.decision.value} ${result.payout} ({', '.join(result.reasons)})"
                             + (f"; review: {'; '.join(review)}" if review else "; straight-through"))
