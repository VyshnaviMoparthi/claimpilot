"""Postgres-backed job queue for claim processing.

- enqueue:   one active job per claim (unique partial index), so double-clicks can't double-process
- take_next: FOR UPDATE SKIP LOCKED, so many workers can poll at once without taking the same job
- retries:   failed attempts go back to the queue with exponential backoff, up to job_max_attempts
- reaper:    a job stuck in 'running' (worker crashed) is put back in the queue
"""
from __future__ import annotations

import psycopg

from .config import settings
from .db import connection, one


class JobExists(RuntimeError):
    pass


def enqueue(claim_id: str) -> int:
    with connection() as conn:
        try:
            return one(conn.execute("INSERT INTO claim_jobs (claim_id) VALUES (%s) RETURNING job_id",
                                    (claim_id,)).fetchone())["job_id"]
        except psycopg.errors.UniqueViolation as e:
            conn.rollback()
            raise JobExists(f"{claim_id} is already queued or being processed") from e


def take_next(worker_id: str) -> dict | None:
    with connection() as conn:
        return conn.execute(
            """UPDATE claim_jobs SET status='running', attempts=attempts+1, started_at=now(), worker_id=%s
               WHERE job_id = (SELECT job_id FROM claim_jobs
                               WHERE status='queued' AND available_at <= now()
                               ORDER BY available_at, job_id
                               FOR UPDATE SKIP LOCKED LIMIT 1)
               RETURNING *""", (worker_id,)).fetchone()


def complete(job_id: int, result: str) -> None:
    with connection() as conn:
        conn.execute("UPDATE claim_jobs SET status='done', result=%s, error=NULL, finished_at=now() "
                     "WHERE job_id=%s", (result, job_id))


def fail(job: dict, error: str, retryable: bool = True) -> str:
    """Retry with backoff (30s, 120s, ...) or give up. Returns the new status."""
    final = not retryable or job["attempts"] >= settings.job_max_attempts
    with connection() as conn:
        if final:
            conn.execute("UPDATE claim_jobs SET status='failed', error=%s, finished_at=now() WHERE job_id=%s",
                         (error[:2000], job["job_id"]))
            return "failed"
        backoff = 30 * 4 ** (job["attempts"] - 1)
        conn.execute("UPDATE claim_jobs SET status='queued', error=%s, "
                     "available_at = now() + make_interval(secs => %s) WHERE job_id=%s",
                     (error[:2000], backoff, job["job_id"]))
        return "queued"


def requeue_stuck() -> int:
    with connection() as conn:
        return conn.execute(
            """UPDATE claim_jobs SET status='queued', available_at=now(), error='re-queued: worker stopped responding'
               WHERE status='running' AND started_at < now() - make_interval(mins => %s)
               RETURNING job_id""", (settings.job_stuck_minutes,)).rowcount


def latest_job(claim_id: str) -> dict | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM claim_jobs WHERE claim_id=%s ORDER BY job_id DESC LIMIT 1",
                            (claim_id,)).fetchone()
