"""Read-only data access used by the agent tools. All SQL lives here."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from .db import connection, one
from .domain.models import Claim, LineItem, Policy, Vehicle
from .llm import cost_tracked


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


# ---------------------------------------------------------------- writes / views for the API

def create_claim(data: dict, idempotency_key: str | None) -> tuple[str, bool]:
    """Insert a claim + line items in one transaction. Returns (claim_id, created). Re-sending the same
    Idempotency-Key returns the original claim instead of creating a duplicate."""
    with connection() as conn, conn.transaction():
        if idempotency_key:
            row = conn.execute("SELECT claim_id FROM claims WHERE idempotency_key=%s", (idempotency_key,)).fetchone()
            if row:
                return row["claim_id"], False
        claim_id = "CLM-%06d" % one(conn.execute("SELECT nextval('claim_number_seq') n").fetchone())["n"]
        items = data["line_items"]
        claimed = data.get("claimed_amount")
        if claimed is None:
            claimed = sum(Decimal(str(i["quantity"])) * Decimal(str(i["unit_price"])) for i in items)
        conn.execute(
            """INSERT INTO claims (claim_id, policy_number, incident_date, reported_date, incident_type,
                                   incident_state, description, police_report, claimed_amount, rental_days,
                                   idempotency_key)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (claim_id, data["policy_number"], data["incident_date"], data["reported_date"], data["incident_type"],
             data["incident_state"].upper(), data["description"], data["police_report"], claimed,
             data["rental_days"], idempotency_key))
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO claim_line_items (claim_id, category, description, quantity, unit_price) "
                            "VALUES (%s,%s,%s,%s,%s)",
                            [(claim_id, i["category"], i["description"], i["quantity"], i["unit_price"])
                             for i in items])
    return claim_id, True


def policy_exists(policy_number: str) -> bool:
    with connection() as conn:
        return conn.execute("SELECT 1 FROM policies WHERE policy_number=%s", (policy_number,)).fetchone() is not None


def list_claims(status: str | None, limit: int, offset: int) -> list[dict]:
    with connection() as conn:
        return conn.execute(
            """SELECT c.claim_id, c.policy_number, c.incident_type, c.incident_date, c.claimed_amount, c.status,
                      c.updated_at, d.decision, d.payout_amount, d.decided_by
               FROM claims c LEFT JOIN claim_decisions d USING (claim_id)
               WHERE (%(s)s::text IS NULL OR c.status = %(s)s)
               ORDER BY c.updated_at DESC, c.claim_id LIMIT %(l)s OFFSET %(o)s""",
            dict(s=status, l=limit, o=offset)).fetchall()


def claim_view(claim_id: str) -> dict:
    """Everything an adjuster needs on one screen."""
    claim = get_claim(claim_id)
    policy = get_policy(claim.policy_number)
    vehicle = get_vehicle(policy.vin)
    with connection() as conn:
        status = one(conn.execute("SELECT status FROM claims WHERE claim_id=%s", (claim_id,)).fetchone())["status"]
        run = conn.execute("""SELECT run_id, status, graph_version, started_at, finished_at, total_tokens,
                                     total_cost_usd, error FROM workflow_runs WHERE claim_id=%s
                              ORDER BY started_at DESC LIMIT 1""", (claim_id,)).fetchone()
        steps = conn.execute("""SELECT agent_name, reasoning, output, model, latency_ms, prompt_tokens,
                                       completion_tokens, created_at,
                                       (SELECT count(*) FROM tool_calls t WHERE t.step_id = s.step_id) AS tool_calls
                                FROM agent_steps s WHERE run_id=%s ORDER BY step_id""",
                             (run["run_id"],)).fetchall() if run else []
        approval = conn.execute("""SELECT approval_id, status, reason_for_review, recommended_decision,
                                          recommended_payout, reviewer, final_payout, reviewer_notes,
                                          requested_at, decided_at
                                   FROM approvals WHERE run_id=%s""", (run["run_id"],)).fetchone() if run else None
        decision = conn.execute("SELECT * FROM claim_decisions WHERE claim_id=%s", (claim_id,)).fetchone()
        job = conn.execute("SELECT job_id, status, attempts, result, error, created_at, finished_at "
                           "FROM claim_jobs WHERE claim_id=%s ORDER BY job_id DESC LIMIT 1", (claim_id,)).fetchone()
    return {"claim": claim.model_dump(mode="json") | {"status": status},
            "policy": policy.model_dump(mode="json"), "vehicle": vehicle.model_dump(mode="json"),
            "run": run, "steps": steps, "approval": approval, "decision": decision, "job": job}


def metrics() -> dict:
    with connection() as conn:
        by_status = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, count(*) n FROM claims GROUP BY status").fetchall()}
        d = one(conn.execute("""SELECT count(*) total,
                                   count(*) FILTER (WHERE decided_by = 'auto') auto,
                                   count(*) FILTER (WHERE decision = 'approve') approved,
                                   coalesce(sum(payout_amount), 0) paid
                            FROM claim_decisions""").fetchone())
        # Agent time = run start -> decide step. Human wait time is measured separately (approvals).
        r = one(conn.execute("""SELECT count(*) runs,
                                   count(*) FILTER (WHERE r.status='failed') failed,
                                   avg(extract(epoch FROM d.created_at - r.started_at)) avg_seconds,
                                   coalesce(sum(r.total_tokens), 0) tokens,
                                   coalesce(sum(r.total_cost_usd), 0) cost,
                                   avg(r.llm_calls) FILTER (WHERE r.status <> 'failed') llm_calls
                            FROM workflow_runs r
                            LEFT JOIN agent_steps d ON d.run_id = r.run_id AND d.agent_name = 'decide'
                            WHERE r.started_at > now() - interval '7 days'""").fetchone())
        a = one(conn.execute("""SELECT count(*) FILTER (WHERE status='pending') pending,
                                   count(*) FILTER (WHERE status='overridden') overridden,
                                   count(*) FILTER (WHERE status IN ('approved','overridden')) reviewed,
                                   avg(extract(epoch FROM decided_at - requested_at) / 60)
                                       FILTER (WHERE status IN ('approved','overridden')) avg_review_minutes
                            FROM approvals""").fetchone())
        q = {x["status"]: x["n"] for x in conn.execute(
            "SELECT status, count(*) n FROM claim_jobs GROUP BY status").fetchall()}
    return {
        "claims_by_status": by_status,
        "decisions": {"total": d["total"], "straight_through": d["auto"], "approved": d["approved"],
                      "total_paid": float(d["paid"]),
                      "straight_through_rate": round(d["auto"] / d["total"], 3) if d["total"] else None},
        "reviews": {"pending": a["pending"], "reviewed": a["reviewed"], "overridden": a["overridden"],
                    "avg_review_minutes": round(float(a["avg_review_minutes"]), 1) if a["avg_review_minutes"] else None,
                    "override_rate": round(a["overridden"] / a["reviewed"], 3) if a["reviewed"] else None},
        "runs_7d": {"runs": r["runs"], "failed": r["failed"],
                    "avg_seconds": round(float(r["avg_seconds"]), 2) if r["avg_seconds"] else None,
                    "tokens": int(r["tokens"]), "cost_usd": float(r["cost"]),
                    "cost_tracked": cost_tracked(),
                    "avg_llm_calls": round(float(r["llm_calls"]), 1) if r["llm_calls"] else None},
        "queue": q,
    }
