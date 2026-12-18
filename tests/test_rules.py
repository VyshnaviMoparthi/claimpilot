from datetime import date
from decimal import Decimal as D

import pytest

from claimpilot.domain import rules
from claimpilot.domain.models import (
    Claim,
    Decision,
    IncidentType,
    LineCategory,
    LineItem,
    PlanCode,
    Policy,
    Vehicle,
    VehicleUse,
)


def policy(plan=PlanCode.STANDARD, **kw) -> Policy:
    base = dict(policy_number="POL-1", customer_id="CUS-1", vin="VIN1", plan_code=plan,
                effective_date=date(2026, 1, 1), expiration_date=date(2027, 1, 1), status="active",
                collision_deductible=D(500), comprehensive_deductible=D(500),
                liability_limit=D(100000), annual_premium=D(1500))
    if plan == PlanCode.BASIC:
        base.update(collision_deductible=None, comprehensive_deductible=None)
    if plan == PlanCode.PREMIUM:
        base.update(collision_deductible=D(250), comprehensive_deductible=D(250), rental_daily_limit=D(40))
    base.update(kw)
    return Policy(**base)


VEH = Vehicle(vin="VIN1", customer_id="CUS-1", make="Toyota", model="Camry", year=2022, market_value=D(20000))


def claim(itype=IncidentType.COLLISION, damage="3000", **kw) -> Claim:
    items = [LineItem(category=LineCategory.PARTS, description="parts", unit_price=D(damage))]
    base = dict(claim_id="CLM-1", policy_number="POL-1", incident_date=date(2026, 6, 1),
                reported_date=date(2026, 6, 3), incident_type=itype, incident_state="TX",
                description="x", police_report=True, claimed_amount=D(damage), line_items=items)
    base.update(kw)
    return Claim(**base)


def test_covered_collision_pays_minus_deductible():
    r = rules.evaluate_claim(claim(), policy(), VEH, VehicleUse.PERSONAL)
    assert r.decision == Decision.APPROVE and r.payout == D("2500.00")


def test_basic_plan_has_no_collision():
    r = rules.evaluate_claim(claim(), policy(PlanCode.BASIC), VEH, VehicleUse.PERSONAL)
    assert r.reasons == [rules.R_NO_COLLISION]


@pytest.mark.parametrize("use,plan,denied", [
    (VehicleUse.COMMERCIAL, PlanCode.PREMIUM, True),
    (VehicleUse.RACING, PlanCode.PREMIUM, True),
    (VehicleUse.RIDESHARE, PlanCode.STANDARD, True),
    (VehicleUse.RIDESHARE, PlanCode.PREMIUM, False),
])
def test_vehicle_use_exclusions(use, plan, denied):
    r = rules.evaluate_claim(claim(), policy(plan), VEH, use)
    assert (r.decision == Decision.DENY) == denied


def test_late_report_denied():
    r = rules.evaluate_claim(claim(reported_date=date(2026, 7, 15)), policy(), VEH, VehicleUse.PERSONAL)
    assert r.reasons == [rules.R_LATE_REPORT]


def test_incident_after_cancellation_denied():
    r = rules.evaluate_claim(claim(), policy(cancelled_date=date(2026, 5, 1), status="cancelled"), VEH,
                             VehicleUse.PERSONAL)
    assert r.reasons == [rules.R_POLICY_CANCELLED]


def test_theft_needs_police_report():
    r = rules.evaluate_claim(claim(IncidentType.THEFT, police_report=False), policy(), VEH, VehicleUse.PERSONAL)
    assert r.reasons == [rules.R_THEFT_NO_POLICE]


def test_total_loss_capped_at_market_value():
    r = rules.evaluate_claim(claim(damage="18000"), policy(), VEH, VehicleUse.PERSONAL)
    assert r.total_loss and r.payout == D("19500.00")


def test_premium_glass_has_no_deductible():
    r = rules.evaluate_claim(claim(IncidentType.GLASS, damage="800"), policy(PlanCode.PREMIUM), VEH, VehicleUse.PERSONAL)
    assert r.payout == D("800.00") and r.deductible_applied == 0


def test_rental_capped_at_daily_limit_and_30_days():
    c = claim(rental_days=35)
    c.line_items.append(LineItem(category=LineCategory.RENTAL, description="rental", quantity=D(35), unit_price=D(55)))
    r = rules.evaluate_claim(c, policy(PlanCode.PREMIUM), VEH, VehicleUse.PERSONAL)
    assert r.payout == D(2750) + D(40) * 30 and rules.R_RENTAL_CAPPED in r.reasons


def test_below_deductible_denied():
    r = rules.evaluate_claim(claim(damage="300"), policy(), VEH, VehicleUse.PERSONAL)
    assert r.reasons == [rules.R_BELOW_DEDUCTIBLE]


def test_review_rules():
    small = rules.evaluate_claim(claim(), policy(), VEH, VehicleUse.PERSONAL)
    assert rules.needs_human_review(small, claim(), policy(), fraud_flagged=False) == []
    big = rules.evaluate_claim(claim(damage="9000"), policy(), VEH, VehicleUse.PERSONAL)
    assert rules.needs_human_review(big, claim(), policy(), fraud_flagged=False)
    assert rules.needs_human_review(small, claim(), policy(), fraud_flagged=True)
