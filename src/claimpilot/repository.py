"""Read-only data access used by the agent tools. All SQL lives here."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from .db import connection
from .domain.models import Claim, LineItem, Policy, Vehicle


class NotFound(LookupError):
    pass


def get_claim(claim_id: str) -> Claim:
    with connection() as conn:
        row = conn.execute("SELECT * FROM claims WHERE claim_id = %s", (claim_id,)).fetchone()
        if not row:
            raise NotFound(f"claim {claim_id} not found")
        items = conn.execute(
            "SELECT category, description, quantity, unit_price FROM claim_line_items "
            "WHERE claim_id = %s ORDER BY line_id", (claim_id,)).fetchall()
    return Claim(**{k: row[k] for k in Claim.model_fields if k in row},
                 line_items=[LineItem(**i) for i in items])


def get_policy(policy_number: str) -> Policy:
    with connection() as conn:
        row = conn.execute("SELECT * FROM policies WHERE policy_number = %s", (policy_number,)).fetchone()
    if not row:
        raise NotFound(f"policy {policy_number} not found")
    return Policy(**row)


def get_vehicle(vin: str) -> Vehicle:
    with connection() as conn:
        row = conn.execute("SELECT * FROM vehicles WHERE vin = %s", (vin,)).fetchone()
    if not row:
        raise NotFound(f"vehicle {vin} not found")
    return Vehicle(**row)


def get_customer(customer_id: str) -> dict:
    with connection() as conn:
        row = conn.execute("SELECT customer_id, full_name, state, date_of_birth FROM customers "
                           "WHERE customer_id = %s", (customer_id,)).fetchone()
    if not row:
        raise NotFound(f"customer {customer_id} not found")
    return row


def prior_claims(policy_number: str, before: date, exclude_claim_id: str, days: int = 365) -> list[dict]:
    """Claims on the same policy reported before this one, within a look-back window."""
    with connection() as conn:
        return conn.execute(
            """SELECT claim_id, incident_date, reported_date, incident_type, claimed_amount, status
               FROM claims
               WHERE policy_number = %s AND claim_id <> %s
                 AND reported_date <= %s AND incident_date >= %s
               ORDER BY reported_date""",
            (policy_number, exclude_claim_id, before, before - timedelta(days=days))).fetchall()


def find_duplicates(claim: Claim) -> list[str]:
    """Earlier claims for the same policy, incident date and incident type."""
    with connection() as conn:
        rows = conn.execute(
            """SELECT claim_id FROM claims
               WHERE policy_number = %s AND incident_date = %s AND incident_type = %s
                 AND claim_id <> %s
                 AND (reported_date < %s OR (reported_date = %s AND claim_id < %s))""",
            (claim.policy_number, claim.incident_date, claim.incident_type.value, claim.claim_id,
             claim.reported_date, claim.reported_date, claim.claim_id)).fetchall()
    return [r["claim_id"] for r in rows]


def to_float(x: Decimal | None) -> float | None:
    return None if x is None else float(x)
