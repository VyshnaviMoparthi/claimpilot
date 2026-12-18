"""LangChain tools the agents can call. Thin wrappers: validate input, call the domain code,
return JSON-safe dicts. Errors are returned as {"error": ...} so the agent can recover instead
of crashing the graph.

Tool groups (bound per agent in step 4):
  INTAKE_TOOLS   -> get_claim_details, get_policy_details
  COVERAGE_TOOLS -> get_policy_details, search_policy_wording
  FRAUD_TOOLS    -> get_claim_history, score_fraud
  ESTIMATE_TOOLS -> check_estimate
"""
from __future__ import annotations

import functools
import logging
import time

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from .. import repository as repo
from ..domain.models import PlanCode, VehicleUse
from ..estimate.checker import check_estimate as _check_estimate
from ..fraud.scorer import score_claim
from ..rag.retriever import search_policy

log = logging.getLogger("claimpilot.tools")


def safe(fn):
    """Log latency, never raise into the graph."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        start = time.perf_counter()
        try:
            out = fn(*args, **kwargs)
            log.info("tool=%s ok ms=%d", fn.__name__, (time.perf_counter() - start) * 1000)
            return out
        except repo.NotFound as e:
            return {"error": str(e)}
        except Exception as e:
            log.exception("tool=%s failed", fn.__name__)
            return {"error": f"{type(e).__name__}: {e}"}
    return wrapper


class ClaimIdInput(BaseModel):
    claim_id: str = Field(description="Claim ID, e.g. CLM-000123")


class PolicyInput(BaseModel):
    policy_number: str = Field(description="Policy number, e.g. POL-2025-000123")


class PolicySearchInput(BaseModel):
    plan_code: PlanCode = Field(description="The claimant's plan: BASIC, STANDARD or PREMIUM")
    question: str = Field(description="What to look up in the policy wording, e.g. 'is rideshare use covered?'")


class EstimateInput(BaseModel):
    claim_id: str = Field(description="Claim ID")
    vehicle_use: VehicleUse = Field(description="How the car was being used, as determined from the claim description")
    is_duplicate: bool = Field(default=False, description="True if the fraud check found a duplicate claim")


@tool("get_claim_details", args_schema=ClaimIdInput)
@safe
def get_claim_details(claim_id: str) -> dict:
    """Get a claim: dates, incident type, customer description, police report flag, line items."""
    return repo.get_claim(claim_id).model_dump(mode="json")


@tool("get_policy_details", args_schema=PolicyInput)
@safe
def get_policy_details(policy_number: str) -> dict:
    """Get the policy declarations: plan, dates, status, deductibles, limits, plus the insured vehicle."""
    policy = repo.get_policy(policy_number)
    vehicle = repo.get_vehicle(policy.vin)
    return {"policy": policy.model_dump(mode="json"), "vehicle": vehicle.model_dump(mode="json")}


@tool("search_policy_wording", args_schema=PolicySearchInput)
@safe
def search_policy_wording(plan_code: PlanCode, question: str) -> dict:
    """Search the claimant's policy document. Returns passages with citations. Only cite what is returned."""
    hits = search_policy(PlanCode(plan_code).value, question, k=3)
    return {"passages": [{"citation": h.citation, "text": h.content} for h in hits]}


@tool("get_claim_history", args_schema=ClaimIdInput)
@safe
def get_claim_history(claim_id: str) -> dict:
    """Other claims on the same policy in the 12 months before this claim, and any exact duplicates."""
    claim = repo.get_claim(claim_id)
    prior = repo.prior_claims(claim.policy_number, claim.reported_date, claim.claim_id)
    return {"prior_claims": [{k: str(v) for k, v in p.items()} for p in prior],
            "duplicates": repo.find_duplicates(claim)}


@tool("score_fraud", args_schema=ClaimIdInput)
@safe
def score_fraud(claim_id: str) -> dict:
    """Fraud assessment: rule signals with explanations, optional ML score, combined score, flagged yes/no."""
    return score_claim(claim_id).model_dump(mode="json")


@tool("check_estimate", args_schema=EstimateInput)
@safe
def check_estimate(claim_id: str, vehicle_use: VehicleUse, is_duplicate: bool = False) -> dict:
    """Validate the repair estimate and compute the payout with the deterministic rules engine.
    The returned payout and decision are authoritative; do not recalculate them."""
    return _check_estimate(claim_id, VehicleUse(vehicle_use), is_duplicate).model_dump(mode="json")


INTAKE_TOOLS = [get_claim_details, get_policy_details]
COVERAGE_TOOLS = [get_policy_details, search_policy_wording]
FRAUD_TOOLS = [get_claim_history, score_fraud]
ESTIMATE_TOOLS = [check_estimate]
ALL_TOOLS = [get_claim_details, get_policy_details, search_policy_wording, get_claim_history, score_fraud, check_estimate]
