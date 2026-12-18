"""Validate the repair estimate, then compute the payout with the rules engine."""
from __future__ import annotations

from decimal import Decimal
from enum import Enum

from pydantic import BaseModel

from .. import repository as repo
from ..domain.models import Claim, IncidentType, LineCategory, RuleResult, Vehicle, VehicleUse
from ..domain.rules import evaluate_claim

LABOR_RATE_RANGE = (Decimal(50), Decimal(175))   # $/hour, typical US body shop range
MAX_LABOR_HOURS = Decimal(60)
MAX_RENTAL_RATE = Decimal(120)
MISMATCH_TOLERANCE = Decimal("1.00")

EXPECTED_CATEGORIES = {
    IncidentType.GLASS: {LineCategory.GLASS, LineCategory.LABOR, LineCategory.RENTAL},
    IncidentType.THEFT: {LineCategory.OTHER, LineCategory.RENTAL, LineCategory.TOWING},
}


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"        # adjuster should look
    ERROR = "error"            # estimate cannot be trusted as-is


class EstimateIssue(BaseModel):
    code: str
    severity: Severity
    detail: str


class EstimateReport(BaseModel):
    claim_id: str
    line_item_total: Decimal
    claimed_amount: Decimal
    damage_total: Decimal
    rental_total: Decimal
    vehicle_market_value: Decimal
    issues: list[EstimateIssue]
    rule_result: RuleResult

    @property
    def has_errors(self) -> bool:
        return any(i.severity == Severity.ERROR for i in self.issues)


def validate_line_items(claim: Claim, vehicle: Vehicle) -> list[EstimateIssue]:
    issues: list[EstimateIssue] = []
    items = claim.line_items
    total = sum((li.total for li in items), Decimal(0))

    if not items:
        return [EstimateIssue(code="NO_ESTIMATE", severity=Severity.ERROR, detail="no line items on the claim")]
    if abs(total - claim.claimed_amount) > MISMATCH_TOLERANCE:
        issues.append(EstimateIssue(code="TOTAL_MISMATCH", severity=Severity.ERROR,
                                    detail=f"line items add up to ${total:,.2f} but claim says ${claim.claimed_amount:,.2f}"))
    for li in items:
        if li.unit_price <= 0 or li.quantity <= 0:
            issues.append(EstimateIssue(code="NON_POSITIVE_LINE", severity=Severity.ERROR,
                                        detail=f"'{li.description}' has quantity {li.quantity} x ${li.unit_price}"))
        if li.category == LineCategory.LABOR and li.quantity > 1:
            lo, hi = LABOR_RATE_RANGE
            if not lo <= li.unit_price <= hi:
                issues.append(EstimateIssue(code="LABOR_RATE_OUT_OF_RANGE", severity=Severity.WARNING,
                                            detail=f"labor rate ${li.unit_price}/hr outside ${lo}-${hi}"))
            if li.quantity > MAX_LABOR_HOURS:
                issues.append(EstimateIssue(code="EXCESSIVE_LABOR_HOURS", severity=Severity.WARNING,
                                            detail=f"{li.quantity} labor hours"))
        if li.category == LineCategory.RENTAL and li.unit_price > MAX_RENTAL_RATE:
            issues.append(EstimateIssue(code="HIGH_RENTAL_RATE", severity=Severity.WARNING,
                                        detail=f"rental at ${li.unit_price}/day"))

    allowed = EXPECTED_CATEGORIES.get(claim.incident_type)
    if allowed:
        odd = sorted({li.category.value for li in items} - {c.value for c in allowed})
        if odd:
            issues.append(EstimateIssue(code="CATEGORY_MISMATCH", severity=Severity.WARNING,
                                        detail=f"{claim.incident_type.value} claim includes {', '.join(odd)} items"))

    rental_days_billed = sum((li.quantity for li in items if li.category == LineCategory.RENTAL), Decimal(0))
    if rental_days_billed != claim.rental_days:
        issues.append(EstimateIssue(code="RENTAL_DAYS_MISMATCH", severity=Severity.WARNING,
                                    detail=f"{rental_days_billed} rental days billed, {claim.rental_days} reported"))

    damage = sum((li.total for li in items if li.category != LineCategory.RENTAL), Decimal(0))
    if damage > vehicle.market_value * Decimal("0.75"):
        issues.append(EstimateIssue(code="POSSIBLE_TOTAL_LOSS", severity=Severity.INFO,
                                    detail=f"repairs ${damage:,.0f} vs vehicle value ${vehicle.market_value:,.0f}"))
    return issues


def check_estimate(claim_id: str, vehicle_use: VehicleUse, is_duplicate: bool = False) -> EstimateReport:
    """vehicle_use comes from the Intake Agent (read from free text); is_duplicate from the Fraud tool."""
    claim = repo.get_claim(claim_id)
    policy = repo.get_policy(claim.policy_number)
    vehicle = repo.get_vehicle(policy.vin)
    items = claim.line_items
    return EstimateReport(
        claim_id=claim_id,
        line_item_total=sum((li.total for li in items), Decimal(0)),
        claimed_amount=claim.claimed_amount,
        damage_total=sum((li.total for li in items if li.category != LineCategory.RENTAL), Decimal(0)),
        rental_total=sum((li.total for li in items if li.category == LineCategory.RENTAL), Decimal(0)),
        vehicle_market_value=vehicle.market_value,
        issues=validate_line_items(claim, vehicle),
        rule_result=evaluate_claim(claim, policy, vehicle, vehicle_use, is_duplicate=is_duplicate),
    )
