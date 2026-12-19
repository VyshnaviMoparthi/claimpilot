"""Audit trail: workflow_runs -> agent_steps -> tool_calls. Writes never break the graph."""
from __future__ import annotations

import json
import logging
import uuid

from .db import connection, one
from .llm import cost_usd

log = logging.getLogger("claimpilot.audit")


def _j(x) -> str:
    return json.dumps(x, default=str)


def create_run(claim_id: str, graph_version: str) -> tuple[str, str]:
    run_id = str(uuid.uuid4())
    thread_id = f"{claim_id}:{run_id}"
    with connection() as conn:
        conn.execute("INSERT INTO workflow_runs (run_id, claim_id, thread_id, graph_version, status) "
                     "VALUES (%s,%s,%s,%s,'running')", (run_id, claim_id, thread_id, graph_version))
    return run_id, thread_id


def finish_run(run_id: str, status: str, error: str | None = None) -> None:
    finished = status in ("completed", "failed")
    with connection() as conn:
        conn.execute("UPDATE workflow_runs SET status=%s, error=%s, "
                     "finished_at = CASE WHEN %s THEN now() ELSE NULL END WHERE run_id=%s",
                     (status, error, finished, run_id))


def set_claim_status(claim_id: str, status: str) -> None:
    with connection() as conn:
        conn.execute("UPDATE claims SET status=%s, updated_at=now() WHERE claim_id=%s", (status, claim_id))


def record_step(run_id: str, agent: str, *, input: dict, output: dict, reasoning: str, model: str,
                prompt_tokens: int = 0, completion_tokens: int = 0, latency_ms: int = 0,
                tool_calls: list | None = None, llm_calls: int = 0) -> None:
    try:
        with connection() as conn, conn.transaction():
            step_id = one(conn.execute(
                """INSERT INTO agent_steps (run_id, agent_name, input, output, reasoning, model,
                                            prompt_tokens, completion_tokens, llm_calls, latency_ms)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING step_id""",
                (run_id, agent, _j(input), _j(output), reasoning, model, prompt_tokens, completion_tokens,
                 llm_calls, latency_ms)).fetchone())["step_id"]
            for t in tool_calls or []:
                conn.execute("INSERT INTO tool_calls (step_id, tool_name, arguments, result, success, latency_ms) "
                             "VALUES (%s,%s,%s,%s,%s,%s)",
                             (step_id, t.tool_name, _j(t.arguments), _j(t.result), t.success, t.latency_ms))
            conn.execute("UPDATE workflow_runs SET total_tokens = total_tokens + %s, "
                         "total_cost_usd = total_cost_usd + %s, llm_calls = llm_calls + %s WHERE run_id=%s",
                         (prompt_tokens + completion_tokens, cost_usd(prompt_tokens, completion_tokens),
                          llm_calls, run_id))
    except Exception:  # noqa: BLE001 - auditing must never take down a claim
        log.exception("failed to record step %s for run %s", agent, run_id)


# ---------------------------------------------------------------- human-in-the-loop

def create_approval(claim_id: str, run_id: str, reasons: list[str], decision: str, payout) -> str:
    """Idempotent: the review node runs again when resumed, so one run never creates two approvals."""
    with connection() as conn:
        conn.execute(
            """INSERT INTO approvals (claim_id, run_id, reason_for_review, recommended_decision, recommended_payout)
               VALUES (%s,%s,%s,%s,%s) ON CONFLICT (run_id) DO NOTHING""",
            (claim_id, run_id, "; ".join(reasons), decision, payout))
        row = one(conn.execute("SELECT approval_id FROM approvals WHERE run_id=%s", (run_id,)).fetchone())
        return str(row["approval_id"])


def complete_approval(approval_id: str, status: str, reviewer: str, final_payout, notes: str) -> None:
    with connection() as conn:
        conn.execute("""UPDATE approvals SET status=%s, reviewer=%s, final_payout=%s, reviewer_notes=%s,
                        decided_at=now() WHERE approval_id=%s""",
                     (status, reviewer, final_payout, notes, approval_id))


def save_decision(claim_id: str, decision: str, payout, decided_by: str, denial_reason: str | None,
                  letter_text: str) -> None:
    with connection() as conn:
        conn.execute(
            """INSERT INTO claim_decisions (claim_id, decision, payout_amount, decided_by, denial_reason, letter_text)
               VALUES (%s,%s,%s,%s,%s,%s)
               ON CONFLICT (claim_id) DO UPDATE SET decision=EXCLUDED.decision, payout_amount=EXCLUDED.payout_amount,
                 decided_by=EXCLUDED.decided_by, denial_reason=EXCLUDED.denial_reason,
                 letter_text=EXCLUDED.letter_text, decided_at=now()""",
            (claim_id, decision, payout, decided_by, denial_reason, letter_text))


def claim_run(run_id: str) -> bool:
    """Atomically take an interrupted run for resuming. False if someone else already did."""
    with connection() as conn:
        return conn.execute("UPDATE workflow_runs SET status='running' WHERE run_id=%s AND status='interrupted' "
                            "RETURNING run_id", (run_id,)).fetchone() is not None


def latest_run(claim_id: str) -> dict | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM workflow_runs WHERE claim_id=%s ORDER BY started_at DESC LIMIT 1",
                            (claim_id,)).fetchone()


def supersede_open_runs(claim_id: str) -> None:
    """A claim re-run replaces any older run still waiting for review, so only one review is ever open."""
    with connection() as conn, conn.transaction():
        conn.execute("UPDATE workflow_runs SET status='superseded', finished_at=now() "
                     "WHERE claim_id=%s AND status='interrupted'", (claim_id,))
        conn.execute("UPDATE approvals SET status='superseded', decided_at=now() "
                     "WHERE claim_id=%s AND status='pending'", (claim_id,))


def pending_approvals() -> list[dict]:
    with connection() as conn:
        return conn.execute(
            """SELECT a.approval_id, a.claim_id, a.run_id, a.recommended_decision, a.recommended_payout,
                      a.reason_for_review, a.requested_at, c.incident_type, c.claimed_amount
               FROM approvals a JOIN claims c USING (claim_id)
               WHERE a.status='pending' ORDER BY a.requested_at""").fetchall()
