"""Graph nodes. LLM agents gather and judge; the `decide` node is plain code.

Guardrails in this file:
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
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal

from .. import audit
from .. import repository as repo
from ..config import settings
from ..domain import letters, rules
from ..domain.models import Claim, Policy, Vehicle, VehicleUse
from ..estimate.checker import EstimateReport
from ..estimate.checker import check_estimate as run_estimate_check
from ..fraud.scorer import score_claim
from ..llm import get_chat_model, model_name
from ..tools import COVERAGE_TOOLS, ESTIMATE_TOOLS, FRAUD_TOOLS
from . import prompts
from .schemas import (
    CoverageResult,
    CustomerLetter,
    EstimateReview,
    FraudReview,
    IntakeResult,
    ReviewInput,
    SupervisorPlan,
    UseCheck,
)
from .tool_loop import AgentTrace, run_tool_agent, structured_call

log = logging.getLogger("claimpilot.nodes")
WORKERS = ("coverage", "fraud", "estimate")
# Tool-loop turns per agent. Fraud and estimate get everything in one turn (their tools are independent),
# so a second "anything else?" turn is a wasted LLM call. Coverage may search the policy again.
TOOL_TURNS = {"coverage": 2, "fraud": 1, "estimate": 1}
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
                tool_calls=t.tool_calls if t else None, llm_calls=t.llm_calls if t else 0)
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

def quote_customer_text(text: str) -> str:
    """Wrap customer-written text in tags the prompts call untrusted. Tags typed by the customer are defused,
    so the text can't 'close' the block and continue as if it were the system."""
    clean = re.sub(r"</?\s*customer_description\s*>", "[tag removed]", text, flags=re.IGNORECASE)
    return f"<customer_description>\n{clean}\n</customer_description>"


def extract_intake(claim: Claim) -> tuple[IntakeResult, AgentTrace]:
    """The intake agent's LLM step on its own (also used by the component eval)."""
    # Data minimization: the LLM sees the description and incident facts, never name/email/DOB.
    user = (f"incident_type: {claim.incident_type.value}\nincident_date: {claim.incident_date}\n"
            f"police_report: {claim.police_report}\n\n{quote_customer_text(claim.description)}")
    trace = AgentTrace()
    result = structured_call(get_chat_model("intake"), IntakeResult,
                             [("system", prompts.INTAKE), ("human", user)], trace)
    return result, trace


@traced("intake")
def intake(state: dict) -> NodeOut:
    claim = repo.get_claim(state["claim_id"])
    policy = repo.get_policy(claim.policy_number)
    vehicle = repo.get_vehicle(policy.vin)
    audit.set_claim_status(claim.claim_id, "in_review")

    result, trace = extract_intake(claim)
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
        nxt: list[str] = []
        notes: list[str] = []
        rationale, source = "round limit reached", "guardrail"
    elif rounds >= 1:
        # After the first plan, the next step is fully determined by what's done and what coverage found.
        # Asking the LLM here costs a call and can only be overruled by the guardrails anyway.
        nxt, notes = _validate(_default_plan(done) if _required(state) - done else [], state, done)
        rationale = "all required work done" if not nxt else f"next required step: {', '.join(nxt)}"
        source = "rule"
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
            proposed: list[str] = [] if plan.done else [str(w) for w in plan.next_workers]
            rationale, source = plan.rationale, "llm"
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
                                   CoverageResult, min(settings.max_tool_iterations, TOOL_TURNS["coverage"]))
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
                                   FraudReview, min(settings.max_tool_iterations, TOOL_TURNS["fraud"]))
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
                                   EstimateReview, min(settings.max_tool_iterations, TOOL_TURNS["estimate"]))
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
    if intake_r.contains_instructions:
        review.append("description contains text aimed at the system (possible manipulation)")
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
    status = "awaiting_approval" if review else "in_review"   # finalize sets approved/denied
    audit.set_claim_status(claim.claim_id, status)
    out = {"decision": result.decision.value, "payout": str(result.payout),
           "deductible_applied": str(result.deductible_applied), "rule_reasons": result.reasons,
           "total_loss": result.total_loss, "needs_review": bool(review), "review_reasons": review,
           "status": status}
    update = {"decision": out}
    if not review:  # straight-through: the recommendation is final
        update["final"] = {"decision": out["decision"], "payout": out["payout"], "decided_by": "auto",
                           "adjusted_by_reviewer": False}
    return NodeOut(update=update, output=out,
                   reasoning=f"{result.decision.value} ${result.payout} ({', '.join(result.reasons)})"
                             + (f"; review: {'; '.join(review)}" if review else "; straight-through"))


def route_after_decide(state: dict) -> str:
    return "human_review" if state["decision"]["needs_review"] else "verify_approval"


def route_after_verify(state: dict) -> str:
    return "human_review" if state["decision"]["needs_review"] else "letter"


@traced("verify_approval")
def verify_approval(state: dict) -> NodeOut:
    """Last check on the only path with no human: automatic approvals.

    Evals showed the one dangerous mistake is a wrong *approval* (every denial is reviewed anyway): the intake
    agent read "slick tires I run on weekends at the circuit" as personal use and the claim was paid with no
    human. So before paying automatically, a second LLM call reads the description with a deliberately broad
    question. Any sign of non-personal use, or any failure of the check, sends the claim to a human.
    """
    d = dict(state["decision"])
    if state["intake"]["vehicle_use"] != "personal":   # non-personal use was already judged by the rules
        return NodeOut(update={}, output={"checked": False}, reasoning="not needed: vehicle use is not personal")
    trace = AgentTrace()
    try:
        check = structured_call(get_chat_model("verify"), UseCheck,
                                [("system", prompts.VERIFY_USE),
                                 ("human", quote_customer_text(state["claim"]["description"]))], trace)
        flagged, why = check.possible_non_personal_use, check.evidence
    except Exception as e:  # noqa: BLE001 - fail closed: no automatic payment without the check
        flagged, why = True, f"second check failed ({type(e).__name__})"
    if not flagged:
        return NodeOut(update={}, output={"checked": True, "flagged": False},
                       reasoning="second check: no sign of non-personal use", trace=trace)
    d["needs_review"] = True
    d["review_reasons"] = d["review_reasons"] + [f"second check: possible non-personal use ({why})"]
    d["status"] = "awaiting_approval"
    audit.set_claim_status(state["claim_id"], "awaiting_approval")
    return NodeOut(update={"decision": d, "final": None}, output={"checked": True, "flagged": True, "evidence": why},
                   reasoning=f"second check flagged possible non-personal use: {why}", trace=trace)


# ---------------------------------------------------------------- human in the loop

def max_payout(policy: dict, vehicle: dict) -> Decimal:
    """Hard ceiling for any payout, including adjuster overrides: vehicle value + max rental."""
    rental = Decimal(str(policy["rental_daily_limit"] or 0)) * rules.MAX_RENTAL_DAYS
    return Decimal(str(vehicle["market_value"])) + rental


def apply_review(review: ReviewInput, state: dict) -> dict:
    d = state["decision"]
    if review.action == "approve":
        decision, payout = d["decision"], Decimal(d["payout"])
    else:
        decision = review.decision
        payout = Decimal("0") if decision == "deny" else Decimal(str(review.payout)).quantize(Decimal("0.01"))
    cap = max_payout(state["policy"], state["vehicle"])
    if payout > cap:
        raise ValueError(f"payout ${payout} is above the policy maximum ${cap}")
    changed = decision != d["decision"] or payout != Decimal(d["payout"])
    return {"decision": decision, "payout": str(payout), "decided_by": review.reviewer,
            "adjusted_by_reviewer": changed, "reviewer_notes": review.notes}


@traced("human_review")
def human_review(state: dict) -> NodeOut:
    from langgraph.types import interrupt
    d = state["decision"]
    approval_id = audit.create_approval(state["claim_id"], state["run_id"], d["review_reasons"],
                                        d["decision"], d["payout"])
    # Pause here. The graph state is checkpointed in Postgres; resume_claim() continues from this line.
    payload = interrupt({
        "approval_id": approval_id, "claim_id": state["claim_id"],
        "recommended_decision": d["decision"], "recommended_payout": d["payout"],
        "review_reasons": d["review_reasons"], "rule_reasons": d["rule_reasons"],
        "coverage": (state.get("coverage") or {}).get("explanation"),
        "fraud": (state.get("fraud") or {}).get("notes"),
        "estimate": (state.get("estimate") or {}).get("notes"),
    })
    review = ReviewInput.model_validate(payload)
    final = apply_review(review, state)
    audit.complete_approval(approval_id, "overridden" if final["adjusted_by_reviewer"] else "approved",
                            review.reviewer, final["payout"], review.notes)
    return NodeOut(update={"final": final}, output=final | {"approval_id": approval_id},
                   reasoning=(f"{review.reviewer} " + ("accepted the recommendation" if review.action == "approve"
                                                       else "overrode the recommendation")
                              + f": {final['decision']} ${final['payout']}")
                             + (f" ({review.notes})" if review.notes else ""))


# ---------------------------------------------------------------- letter + finalize

@traced("letter")
def letter(state: dict) -> NodeOut:
    f, d = state["final"], state["decision"]
    payout, deductible = Decimal(f["payout"]), Decimal(d["deductible_applied"])
    reason_codes = [] if f["adjusted_by_reviewer"] else d["rule_reasons"]
    allowed = {payout} | ({deductible} if f["decision"] == "approve" and deductible else set())
    reasons = letters.plain_reasons(reason_codes) or [
        "Your claims adjuster reviewed the claim and made this decision."]
    lines = [f"claim_id: {state['claim_id']}", f"decision: {f['decision']}",
             f"payout: {letters.money(payout)}"]
    if f["decision"] == "approve" and deductible:
        lines.append(f"deductible: {letters.money(deductible)}")
    lines.append(f"adjusted_by_reviewer: {str(f['adjusted_by_reviewer']).lower()}")
    lines.append("reasons:\n- " + "\n- ".join(reasons))
    user = "\n".join(lines)
    trace, problems, source = AgentTrace(), [], "llm"
    try:
        drafted = structured_call(get_chat_model("letter"), CustomerLetter,
                                  [("system", prompts.LETTER), ("human", user)], trace)
        problems = letters.check_letter(drafted.body, allowed, f["decision"], payout)
        subject, body = drafted.subject, drafted.body
    except Exception as e:  # noqa: BLE001
        problems = [f"LLM error: {type(e).__name__}"]
    if problems:   # never send an unsafe letter: fall back to the approved template
        source = "template"
        subject, body = letters.template_letter(state["claim_id"], f["decision"], payout, deductible,
                                                reason_codes, f["adjusted_by_reviewer"])
    # PII stays out of the LLM: the real name is filled in only now.
    name = repo.get_customer(state["policy"]["customer_id"])["full_name"]
    body = body.replace(letters.NAME_PLACEHOLDER, name)
    out = {"subject": subject, "body": body, "source": source, "problems": problems}
    return NodeOut(update={"letter": out}, output={k: v for k, v in out.items() if k != "body"},
                   reasoning=f"letter from {source}" + (f"; rejected LLM draft: {'; '.join(problems)}"
                                                        if problems else ""),
                   trace=trace)


@traced("finalize")
def finalize(state: dict) -> NodeOut:
    f, d = state["final"], state["decision"]
    status = "approved" if f["decision"] == "approve" else "denied"
    denial = None if status == "approved" else (", ".join(d["rule_reasons"]) if not f["adjusted_by_reviewer"]
                                                else f.get("reviewer_notes") or "adjuster decision")
    audit.save_decision(state["claim_id"], f["decision"], f["payout"], f["decided_by"], denial,
                        f"{state['letter']['subject']}\n\n{state['letter']['body']}")
    audit.set_claim_status(state["claim_id"], status)
    return NodeOut(update={"status": status}, output={"status": status, "decided_by": f["decided_by"]},
                   reasoning=f"{status} ${f['payout']} by {f['decided_by']}")
