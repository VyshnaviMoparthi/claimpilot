"""Domain models shared by the API, agents, rules engine and data generators."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, Field


class PlanCode(str, Enum):
    BASIC = "BASIC"
    STANDARD = "STANDARD"
    PREMIUM = "PREMIUM"


class IncidentType(str, Enum):
    COLLISION = "collision"
    THEFT = "theft"
    VANDALISM = "vandalism"
    WEATHER = "weather"
    GLASS = "glass"
    FIRE = "fire"
    ANIMAL = "animal"


class VehicleUse(str, Enum):
    PERSONAL = "personal"
    RIDESHARE = "rideshare"
    COMMERCIAL = "commercial"
    RACING = "racing"


class LineCategory(str, Enum):
    PARTS = "parts"
    LABOR = "labor"
    PAINT = "paint"
    GLASS = "glass"
    TOWING = "towing"
    RENTAL = "rental"
    OTHER = "other"


class Policy(BaseModel):
    policy_number: str
    customer_id: str
    vin: str
    plan_code: PlanCode
    effective_date: date
    expiration_date: date
    status: str  # active | lapsed | cancelled
    cancelled_date: date | None = None
    collision_deductible: Decimal | None = None
    comprehensive_deductible: Decimal | None = None
    liability_limit: Decimal
    rental_daily_limit: Decimal | None = None
    annual_premium: Decimal


class Vehicle(BaseModel):
    vin: str
    customer_id: str
    make: str
    model: str
    year: int
    market_value: Decimal


class LineItem(BaseModel):
    category: LineCategory
    description: str
    quantity: Decimal = Decimal(1)
    unit_price: Decimal

    @property
    def total(self) -> Decimal:
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))


class Claim(BaseModel):
    claim_id: str
    policy_number: str
    incident_date: date
    reported_date: date
    incident_type: IncidentType
    incident_state: str
    description: str
    police_report: bool = False
    claimed_amount: Decimal
    rental_days: int = 0
    line_items: list[LineItem] = Field(default_factory=list)


class Decision(str, Enum):
    APPROVE = "approve"
    DENY = "deny"


class RuleResult(BaseModel):
    """Output of the deterministic rules engine. Agents explain it; they never override it silently."""
    decision: Decision
    payout: Decimal
    deductible_applied: Decimal = Decimal(0)
    reasons: list[str] = Field(default_factory=list)  # machine-readable reason codes
    total_loss: bool = False
