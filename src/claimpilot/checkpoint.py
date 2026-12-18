"""Durable graph state. With the Postgres checkpointer, a claim paused for human review survives
process restarts and deploys: any worker can resume it later from the exact same step."""
from __future__ import annotations

import atexit

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

_saver = None


def get_checkpointer():
    global _saver
    if settings.checkpointer == "memory":
        from langgraph.checkpoint.memory import InMemorySaver
        return InMemorySaver()
    if _saver is None:
        from langgraph.checkpoint.postgres import PostgresSaver
        # LangGraph's saver needs autocommit + no prepared statements (safe behind pgbouncer too)
        pool = ConnectionPool(settings.database_url, min_size=1, max_size=5, open=True,
                              kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
        _saver = PostgresSaver(pool)
        _saver.setup()   # creates checkpoint tables if missing (idempotent)
        atexit.register(reset_checkpointer)
    return _saver


def reset_checkpointer() -> None:
    """Drop the cached saver (used by tests to simulate a fresh process)."""
    global _saver
    if _saver is not None:
        _saver.conn.close()
    _saver = None
