import psycopg
import pytest

from claimpilot.config import settings


def _db_ready() -> bool:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=2) as c:
            return c.execute("SELECT count(*) FROM policy_chunks").fetchone()[0] > 0
    except Exception:
        return False


DB_READY = _db_ready()
needs_db = pytest.mark.skipif(not DB_READY, reason="needs Postgres with seeded data + ingested policies "
                                                   "(make up data seed ingest)")
