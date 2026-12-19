"""One-command database setup for a fresh hosted Postgres (e.g. Neon). Safe to run on every deploy.

1. apply db/schema.sql if the tables don't exist yet
2. generate the synthetic data + policy PDFs (deterministic) and load them if the DB is empty
3. index the policy PDFs for RAG (skipped when unchanged)

Usage: python scripts/init_db.py
"""
import os
import subprocess
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("DATABASE_URL", "postgresql://claimpilot:claimpilot@localhost:5432/claimpilot")


def run(script: str, *args: str) -> None:
    subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], check=True)


def main() -> None:
    with psycopg.connect(URL, autocommit=True, prepare_threshold=None) as conn:
        exists = conn.execute("SELECT to_regclass('public.customers') IS NOT NULL").fetchone()[0]
        if not exists:
            print("applying schema")
            conn.execute((ROOT / "db" / "schema.sql").read_text())
        else:
            print("schema already present")
    run("generate_policies.py")
    run("generate_claims.py")
    run("seed_db.py", "--if-empty")
    run("ingest_policies.py")


if __name__ == "__main__":
    main()
