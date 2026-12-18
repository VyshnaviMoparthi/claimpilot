"""Explainable fraud signals computed from claim, policy and history.

Each signal has a weight. The rule score is the capped sum. Signals are the "why" the Fraud
Agent shows the adjuster; the optional ML score is a second opinion, never the only reason.
"""
from __future__ import annotations

from datetime import date

from pydantic import BaseModel

from ..domain.models import Claim, IncidentType, Policy, Vehicle


class Signal(BaseModel):
    code: str
    weight: float
    detail: str
    hard: bool = False          # hard signals force human review on their own


def compute_signals(claim: Claim, policy: Policy, vehicle: Vehicle, prior: list[dict],
                    duplicates: list[str]) -> list[Signal]:
    s: list[Signal] = []
    policy_age = (claim.incident_date - policy.effective_date).days
    lag = (claim.reported_date - claim.incident_date).days
    value = float(vehicle.market_value)
    claimed = float(claim.claimed_amount)

    if duplicates:
        s.append(Signal(code="DUPLICATE_CLAIM", weight=0.9, hard=True,
                        detail=f"same policy, date and incident type as {', '.join(duplicates)}"))
    if 0 <= policy_age <= 30:
        s.append(Signal(code="NEW_POLICY", weight=0.3,
                        detail=f"incident {policy_age} days after policy start"))
    if claim.incident_type == IncidentType.THEFT and not claim.police_report:
        s.append(Signal(code="THEFT_NO_POLICE_REPORT", weight=0.4,
                        detail="theft reported without a police report"))
    if claim.incident_type == IncidentType.THEFT and policy_age <= 30 and value > 25000:
        s.append(Signal(code="HIGH_VALUE_THEFT_NEW_POLICY", weight=0.3, hard=True,
                        detail=f"${value:,.0f} vehicle stolen {policy_age} days after policy start"))
    if lag > 7:
        s.append(Signal(code="DELAYED_REPORT", weight=0.1, detail=f"reported {lag} days after incident"))
    recent = len(prior)
    if recent >= 2:
        s.append(Signal(code="FREQUENT_CLAIMANT", weight=0.2 if recent == 2 else 0.35,
                        detail=f"{recent} other claims on this policy in the last 12 months"))
    if claim.incident_type != IncidentType.THEFT and claimed > 0.9 * value and not claim.police_report:
        s.append(Signal(code="HIGH_CLAIM_NO_REPORT", weight=0.2,
                        detail=f"claim is {claimed / value:.0%} of vehicle value with no police report"))
    return s


def rule_score(signals: list[Signal]) -> float:
    return round(min(1.0, sum(x.weight for x in signals)), 3)


def policy_age_days(claim: Claim, policy: Policy) -> int:
    return (claim.incident_date - policy.effective_date).days


def age_on(dob: date, on: date) -> int:
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))
