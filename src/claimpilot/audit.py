"""Audit trail: workflow_runs -> agent_steps -> tool_calls. Writes never break the graph."""
from __future__ import annotations

import json
import logging
import uuid

from .db import connection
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
    with connection() as conn:
        conn.execute("UPDATE workflow_runs SET status=%s, error=%s, finished_at=now() WHERE run_id=%s",
                     (status, error, run_id))


def set_claim_status(claim_id: str, status: str) -> None:
    with connection() as conn:
        conn.execute("UPDATE claims SET status=%s, updated_at=now() WHERE claim_id=%s", (status, claim_id))


def record_step(run_id: str, agent: str, *, input: dict, output: dict, reasoning: str, model: str,
                prompt_tokens: int = 0, completion_tokens: int = 0, latency_ms: int = 0,
                tool_calls: list | None = None) -> None:
    try:
        with connection() as conn, conn.transaction():
            step_id = conn.execute(
                """INSERT INTO agent_steps (run_id, agent_name, input, output, reasoning, model,
                                            prompt_tokens, completion_tokens, latency_ms)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING step_id""",
                (run_id, agent, _j(input), _j(output), reasoning, model, prompt_tokens, completion_tokens,
                 latency_ms)).fetchone()["step_id"]
            for t in tool_calls or []:
                conn.execute("INSERT INTO tool_calls (step_id, tool_name, arguments, result, success, latency_ms) "
                             "VALUES (%s,%s,%s,%s,%s,%s)",
                             (step_id, t.tool_name, _j(t.arguments), _j(t.result), t.success, t.latency_ms))
            conn.execute("UPDATE workflow_runs SET total_tokens = total_tokens + %s, "
                         "total_cost_usd = total_cost_usd + %s WHERE run_id=%s",
                         (prompt_tokens + completion_tokens, cost_usd(prompt_tokens, completion_tokens), run_id))
    except Exception:  # noqa: BLE001 - auditing must never take down a claim
        log.exception("failed to record step %s for run %s", agent, run_id)
