"""ScriptedChatModel: an offline, deterministic stand-in for an LLM (LLM_PROVIDER=scripted).

It is NOT a smart model. It reads the same prompts the real LLM gets, makes the same tool calls
and returns the same structured outputs using keyword rules. Purpose:
- run the full graph in tests/CI with no API key and no cost
- give a baseline for evals: a real LLM should beat simple keyword rules on messy text
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda

from .schemas import (
    CoverageResult,
    CustomerLetter,
    EstimateReview,
    FraudReview,
    IntakeResult,
    SupervisorPlan,
    UseCheck,
)

USE_KEYWORDS = {
    "rideshare": ["uber", "lyft", "rideshare", "rider"],
    "commercial": ["doordash", "instacart", "deliver", "courier", "packages"],
    "racing": ["track", "autocross", "racing", "speedway", "timed laps"],
}


def _text(messages: Any) -> str:
    """Text of the last human message (accepts LangChain messages or (role, text) tuples)."""
    for m in reversed(list(messages)):
        role, content = (m if isinstance(m, tuple) else (m.type, m.content))
        if role in ("human", "user"):
            return content if isinstance(content, str) else str(content)
    return ""


def _field(text: str, name: str) -> str | None:
    m = re.search(rf"^{name}: (.*)$", text, re.MULTILINE)
    return m.group(1).strip() if m else None


def _tool_json(text: str, tool: str) -> list[dict]:
    lines = text.splitlines()
    out = []
    for i, line in enumerate(lines):
        if line.startswith(f"[{tool}(") and i + 1 < len(lines):
            try:
                out.append(json.loads(lines[i + 1]))
            except json.JSONDecodeError:
                pass
    return out


# ---------------------------------------------------------------- per-role logic

def _intake(text: str) -> IntakeResult:
    m = re.search(r"<customer_description>\n(.*)\n</customer_description>", text, re.DOTALL)
    desc = m.group(1) if m else text
    low = desc.lower()
    use, evidence = "personal", "no mention"
    for u, kws in USE_KEYWORDS.items():
        hit = next((k for k in kws if k in low), None)
        if hit:
            use = u
            evidence = next((s.strip() for s in re.split(r"(?<=[.!?])\s+", desc) if hit in s.lower()), hit)
            break
    flags = ["customer says this claim was submitted before"] if "again" in low else []
    return IntakeResult(vehicle_use=use, vehicle_use_evidence=evidence, confidence=0.9,
                        incident_summary=desc.strip().split(".")[0][:200], red_flags=flags)


def _supervisor(text: str) -> SupervisorPlan:
    m = re.search(r"Specialist status: (\{.*\})", text)
    status = json.loads(m.group(1)) if m else {}
    done = {k for k, v in status.items() if v == "done"}
    not_covered = '"covered": false' in text
    if not {"coverage", "fraud"} <= done:
        nxt = [w for w in ("coverage", "fraud") if w not in done]
        return SupervisorPlan(next_workers=nxt, done=False, rationale="check coverage and fraud in parallel")
    if "estimate" not in done and not not_covered:
        return SupervisorPlan(next_workers=["estimate"], done=False, rationale="loss looks covered; price it")
    return SupervisorPlan(next_workers=[], done=True, rationale="enough information to decide")


def _coverage(text: str) -> CoverageResult:
    itype = _field(text, "incident_type")
    plan = _field(text, "plan_code")
    use = _field(text, "vehicle_use \\(from intake\\)") or "personal"
    ctype = "collision" if itype == "collision" else "comprehensive"
    ded = _field(text, f"{ctype}_deductible")
    period = re.findall(r"\d{4}-\d{2}-\d{2}", _field(text, "policy_period") or "")
    inc = date.fromisoformat(_field(text, "incident_date"))
    rep = date.fromisoformat(_field(text, "reported_date"))
    excl = []
    if len(period) >= 2 and not (date.fromisoformat(period[0]) <= inc <= date.fromisoformat(period[1])):
        excl.append("loss outside the policy period")
    if len(period) == 3 and inc >= date.fromisoformat(period[2]):
        excl.append("loss after the policy was cancelled")
    if (rep - inc).days > 30:
        excl.append("reported more than 30 days after the loss")
    if itype == "theft" and _field(text, "police_report") == "False":
        excl.append("theft not reported to police")
    if use in ("commercial", "racing") or (use == "rideshare" and plan != "PREMIUM"):
        excl.append(f"{use} use exclusion")
    has_cov = ded not in (None, "None")
    covered = has_cov and not excl
    cites = list(dict.fromkeys(re.findall(r'"citation": "([^"]+)"', text)))[:3]
    expl = (f"{ctype.title()} coverage applies with a ${ded} deductible." if covered else
            f"Not covered: {'; '.join(excl) or 'the plan has no ' + ctype + ' coverage'}.")
    return CoverageResult(coverage_type=ctype if has_cov else "none", covered=covered,
                          exclusions_triggered=excl, citations=cites, explanation=expl)


def _fraud(text: str) -> FraudReview:
    a = (_tool_json(text, "score_fraud") or [{}])[-1]
    flagged = bool(a.get("flagged"))
    score = float(a.get("combined_score", 0))
    concerns = [s["detail"] for s in a.get("signals", [])]
    risk = "high" if flagged else "medium" if score >= 0.3 else "low"
    return FraudReview(risk_level=risk, flagged=flagged, concerns=concerns,
                       notes=f"Fraud score {score:.2f}. " + ("; ".join(concerns) or "No fraud signals."))


def _estimate(text: str) -> EstimateReview:
    r = (_tool_json(text, "check_estimate") or [{}])[-1]
    issues = [i["detail"] for i in r.get("issues", [])]
    rr = r.get("rule_result", {})
    return EstimateReview(issues=issues, notes=f"Rules engine: {rr.get('decision')} ${rr.get('payout')}. "
                                               + ("; ".join(issues) or "Estimate looks consistent."))


def _letter(text: str) -> CustomerLetter:
    cid, decision, payout = _field(text, "claim_id"), _field(text, "decision"), _field(text, "payout")
    ded = _field(text, "deductible")
    reasons = " ".join(r[2:] for r in text.split("reasons:", 1)[-1].strip().splitlines())
    if decision == "approve":
        body = (f"Dear {{customer_name}},\n\nYour claim {cid} has been approved. We will pay {payout}"
                + (f" after your {ded} deductible" if ded else "") + f".\n\n{reasons}\n\n"
                "Sincerely,\nClaimPilot Mutual Claims Team")
        return CustomerLetter(subject=f"Your claim {cid} is approved", body=body)
    body = (f"Dear {{customer_name}},\n\nWe are not able to approve claim {cid}. {reasons}\n\n"
            "You can ask for a review within 60 days if you have new information or disagree.\n\n"
            "Sincerely,\nClaimPilot Mutual Claims Team")
    return CustomerLetter(subject=f"Update on claim {cid}", body=body)


def _verify(text: str) -> UseCheck:
    """Keyword stand-in: same keywords as intake, so offline it never disagrees (a real LLM is needed)."""
    r = _intake(text)
    return UseCheck(possible_non_personal_use=r.vehicle_use.value != "personal", evidence=r.vehicle_use_evidence)


STRUCTURED = {IntakeResult: _intake, SupervisorPlan: _supervisor, CoverageResult: _coverage, UseCheck: _verify,
              FraudReview: _fraud, EstimateReview: _estimate, CustomerLetter: _letter}


def _tool_calls(role: str, text: str) -> list[dict]:
    cid, plan = _field(text, "claim_id"), _field(text, "plan_code")
    if role == "coverage":
        itype = _field(text, "incident_type")
        ctype = "collision" if itype == "collision" else "comprehensive"
        use = _field(text, "vehicle_use \\(from intake\\)") or "personal"
        qs = [f"{ctype} coverage deductible", "exclusions and duties after a loss"]
        if use != "personal":
            qs.append(f"{use} use exclusion")
        return [{"name": "search_policy_wording", "args": {"plan_code": plan, "question": q}} for q in qs]
    if role == "fraud":
        return [{"name": "score_fraud", "args": {"claim_id": cid}},
                {"name": "get_claim_history", "args": {"claim_id": cid}}]
    if role == "estimate":
        return [{"name": "check_estimate", "args": {"claim_id": cid, "vehicle_use": _field(text, "vehicle_use"),
                                                    "is_duplicate": _field(text, "is_duplicate") == "true"}}]
    return []


class ScriptedChatModel(BaseChatModel):
    role: str
    tools_bound: bool = False

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # noqa: ARG002
        return ScriptedChatModel(role=self.role, tools_bound=True)

    def with_structured_output(self, schema, *, include_raw: bool = False, **kwargs):  # noqa: ARG002
        fn = STRUCTURED[schema]

        def run(messages):
            parsed = fn(_text(messages))
            raw = AIMessage(content="", usage_metadata={"input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
            return {"raw": raw, "parsed": parsed, "parsing_error": None} if include_raw else parsed
        return RunnableLambda(run)

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        already_called = any(isinstance(m, ToolMessage) for m in messages)
        calls = [] if already_called or not self.tools_bound else _tool_calls(self.role, _text(messages))
        msg = AIMessage(content="" if calls else "I have what I need.",
                        tool_calls=[c | {"id": f"call_{i}", "type": "tool_call"} for i, c in enumerate(calls)])
        return ChatResult(generations=[ChatGeneration(message=msg)])
