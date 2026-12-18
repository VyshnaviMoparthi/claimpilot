from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from ..domain.models import IncidentType, LineCategory


class LineItemIn(BaseModel):
    category: LineCategory
    description: str = Field(min_length=1, max_length=200)
    quantity: Decimal = Field(default=Decimal("1"), gt=0, le=1000)
    unit_price: Decimal = Field(gt=0, le=1_000_000)


class ClaimIn(BaseModel):
    """First notice of loss (FNOL) as submitted by a customer or agent."""
    policy_number: str
    incident_date: date
    reported_date: date | None = None
    incident_type: IncidentType
    incident_state: str = Field(min_length=2, max_length=2)
    description: str = Field(min_length=10, max_length=4000)
    police_report: bool = False
    rental_days: int = Field(default=0, ge=0, le=365)
    line_items: list[LineItemIn] = Field(min_length=1, max_length=100)
    claimed_amount: Decimal | None = Field(default=None, ge=0,
                                           description="Defaults to the sum of line items")

    @model_validator(mode="after")
    def _dates(self):
        today = date.today()
        self.reported_date = self.reported_date or today
        if self.incident_date > today:
            raise ValueError("incident_date is in the future")
        if self.reported_date < self.incident_date:
            raise ValueError("reported_date is before incident_date")
        return self


class ClaimCreated(BaseModel):
    claim_id: str
    job_id: int | None
    status: str
    duplicate_submission: bool = False
