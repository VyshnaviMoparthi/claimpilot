"""Postgres connection pool (shared by tools, API and graph)."""
from __future__ import annotations

import atexit
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

from .config import settings

_pool: ConnectionPool[psycopg.Connection[DictRow]] | None = None


def get_pool() -> ConnectionPool[psycopg.Connection[DictRow]]:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(settings.database_url, min_size=1, max_size=10,
                               connection_class=psycopg.Connection[DictRow],
                               kwargs={"row_factory": dict_row, "prepare_threshold": None}, open=True)
        # prepare_threshold=None: no server-side prepared statements, so a pooled endpoint
        # (PgBouncer in transaction mode, e.g. Neon's "-pooler" host) works too
        atexit.register(close_pool)
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def connection() -> Iterator[psycopg.Connection[DictRow]]:
    with get_pool().connection() as conn:
        yield conn


def one(row: DictRow | None) -> DictRow:
    """A query that must return a row. Fails with a clear message instead of "NoneType is not subscriptable"."""
    if row is None:
        raise LookupError("expected one row, got none")
    return row
