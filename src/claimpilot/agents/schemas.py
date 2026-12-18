"""Structured outputs for every LLM call. Agents never return free text to the graph."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from ..domain.models import VehicleUse

Worker = Literal["coverage", "fraud", "estimate"]


class IntakeResult(BaseModel):
    vehicle_use: VehicleUse = Field(description="How the car was being used at the time of loss, "
                                                "or how it is regularly used if the loss happened while parked")
    vehicle_use_evidence: str = Field(description="Exact words from the description that show the vehicle use; "
                                                  "'no mention' if none")
    confidence: float = Field(ge=0, le=1, description="Confidence in vehicle_use, 0-1")
    incident_summary: str = Field(description="One neutral sentence describing what happened")
    red_flags: list[str] = Field(default_factory=list,
                                 description="Odd details in the description, e.g. 'says submitting again'")


class SupervisorPlan(BaseModel):
    next_workers: list[Worker] = Field(description="Workers to run next. Workers in the same list run in parallel.")
    done: bool = Field(description="True when enough information has been gathered to decide")
    rationale: str = Field(description="One short sentence")


class CoverageResult(BaseModel):
    coverage_type: Literal["collision", "comprehensive", "none"]
    covered: bool = Field(description="True if the policy covers this loss")
    exclusions_triggered: list[str] = Field(default_factory=list,
                                            description="Exclusions or conditions that apply, in plain words")
    citations: list[str] = Field(default_factory=list,
                                 description="Citations exactly as returned by search_policy_wording")
    explanation: str = Field(description="2-3 sentences an adjuster can read")


class FraudReview(BaseModel):
    risk_level: Literal["low", "medium", "high"]
    flagged: bool = Field(description="True if a human must review for possible fraud")
    concerns: list[str] = Field(default_factory=list)
    notes: str = Field(description="2-3 sentences for the adjuster")


class EstimateReview(BaseModel):
    issues: list[str] = Field(default_factory=list, description="Problems with the repair estimate, plain words")
    notes: str = Field(description="2-3 sentences for the adjuster, including the payout the tool returned")
