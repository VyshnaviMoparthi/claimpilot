"""Deterministic business rules.

Design choice: money and hard policy limits are computed in code, not by the LLM.
The LLM agents gather facts (e.g. vehicle use from free text), judge fuzzy things
(fraud signals, document consistency) and explain decisions. This keeps payouts
auditable and repeatable.
"""
from __future__ import annotations

from decimal import Decimal

from .models import (
    Claim,
    Decision,
    IncidentType,
    LineCategory,
    PlanCode,
    Policy,
    RuleResult,
    Vehicle,
    VehicleUse,
)

# ---- Policy constants (must match the policy wording PDFs) ----
REPORTING_WINDOW_DAYS = 30
MAX_RENTAL_DAYS = 30
TOTAL_LOSS_THRESHOLD = Decimal("0.75")     # repair cost > 75% of market value => total loss

# ---- Human-in-the-loop thresholds ----
AUTO_APPROVE_MAX_PAYOUT = Decimal(5000)
NEW_POLICY_DAYS = 30                       # claims this soon after start get a human look

COMPREHENSIVE_TYPES = {
    IncidentType.THEFT, IncidentType.VANDALISM, IncidentType.WEATHER,
    IncidentType.GLASS, IncidentType.FIRE, IncidentType.ANIMAL,
}

# Reason codes (stable strings: used in audit logs, letters and evals)
R_OUTSIDE_PERIOD = "INCIDENT_OUTSIDE_POLICY_PERIOD"
R_POLICY_CANCELLED = "POLICY_CANCELLED"
R_LATE_REPORT = "REPORTED_AFTER_30_DAYS"
R_NO_COLLISION = "NO_COLLISION_COVERAGE"
R_NO_COMPREHENSIVE = "NO_COMPREHENSIVE_COVERAGE"
R_EXCLUDED_USE = "EXCLUDED_VEHICLE_USE"
R_THEFT_NO_POLICE = "THEFT_WITHOUT_POLICE_REPORT"
R_BELOW_DEDUCTIBLE = "BELOW_DEDUCTIBLE"
R_DUPLICATE = "DUPLICATE_CLAIM"
R_TOTAL_LOSS = "TOTAL_LOSS_CAPPED_AT_MARKET_VALUE"
R_RENTAL_CAPPED = "RENTAL_CAPPED"
R_RENTAL_NOT_COVERED = "RENTAL_NOT_COVERED"
R_COVERED = "COVERED"


def _deny(*reasons: str) -> RuleResult:
    return RuleResult(decision=Decision.DENY, payout=Decimal(0), reasons=list(reasons))


def is_excluded_use(plan: PlanCode, use: VehicleUse) -> bool:
    if use in (VehicleUse.COMMERCIAL, VehicleUse.RACING):
        return True
    if use == VehicleUse.RIDESHARE and plan != PlanCode.PREMIUM:
        return True
    return False


def evaluate_claim(
    claim: Claim,
    policy: Policy,
    vehicle: Vehicle,
    vehicle_use: VehicleUse,
    is_duplicate: bool = False,
) -> RuleResult:
    """Apply coverage rules in a fixed order. First failing check wins."""
    if is_duplicate:
        return _deny(R_DUPLICATE)

    # 1. Policy in force on the incident date?
    if not (policy.effective_date <= claim.incident_date <= policy.expiration_date):
        return _deny(R_OUTSIDE_PERIOD)
    if policy.cancelled_date and claim.incident_date >= policy.cancelled_date:
        return _deny(R_POLICY_CANCELLED)

    # 2. Duties after loss
    if (claim.reported_date - claim.incident_date).days > REPORTING_WINDOW_DAYS:
        return _deny(R_LATE_REPORT)
    if claim.incident_type == IncidentType.THEFT and not claim.police_report:
        return _deny(R_THEFT_NO_POLICE)

    # 3. Exclusions
    if is_excluded_use(policy.plan_code, vehicle_use):
        return _deny(R_EXCLUDED_USE)

    # 4. Which coverage applies?
    if claim.incident_type == IncidentType.COLLISION:
        if policy.collision_deductible is None:
            return _deny(R_NO_COLLISION)
        deductible = policy.collision_deductible
    else:
        if policy.comprehensive_deductible is None:
            return _deny(R_NO_COMPREHENSIVE)
        deductible = policy.comprehensive_deductible
        if claim.incident_type == IncidentType.GLASS and policy.plan_code == PlanCode.PREMIUM:
            deductible = Decimal(0)  # Premium: full glass coverage

    # 5. Money
    reasons = [R_COVERED]
    damage = sum((li.total for li in claim.line_items if li.category != LineCategory.RENTAL), Decimal(0))
    total_loss = damage > vehicle.market_value * TOTAL_LOSS_THRESHOLD
    if total_loss:
        damage = vehicle.market_value
        reasons.append(R_TOTAL_LOSS)

    damage_payout = damage - deductible
    if damage_payout <= 0:
        return _deny(R_BELOW_DEDUCTIBLE)

    rental_payout = Decimal(0)
    if claim.rental_days > 0:
        if policy.rental_daily_limit is None:
            reasons.append(R_RENTAL_NOT_COVERED)
        else:
            rental_claimed = sum((li.total for li in claim.line_items if li.category == LineCategory.RENTAL), Decimal(0))
            rental_cap = policy.rental_daily_limit * min(claim.rental_days, MAX_RENTAL_DAYS)
            rental_payout = min(rental_claimed, rental_cap)
            if rental_claimed > rental_cap:
                reasons.append(R_RENTAL_CAPPED)

    return RuleResult(
        decision=Decision.APPROVE,
        payout=(damage_payout + rental_payout).quantize(Decimal("0.01")),
        deductible_applied=deductible,
        reasons=reasons,
        total_loss=total_loss,
    )


def needs_human_review(result: RuleResult, claim: Claim, policy: Policy, fraud_flagged: bool) -> list[str]:
    """Return the reasons a human adjuster must sign off. Empty list = straight-through processing."""
    why: list[str] = []
    if result.decision == Decision.DENY:
        why.append("all denials are reviewed by an adjuster")
    if result.payout > AUTO_APPROVE_MAX_PAYOUT:
        why.append(f"payout over ${AUTO_APPROVE_MAX_PAYOUT:,.0f}")
    if result.total_loss:
        why.append("total loss")
    if fraud_flagged:
        why.append("fraud signals")
    if (claim.incident_date - policy.effective_date).days < NEW_POLICY_DAYS:
        why.append(f"incident within {NEW_POLICY_DAYS} days of policy start")
    return why
