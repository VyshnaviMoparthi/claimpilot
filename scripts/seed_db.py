"""Load data/seed/*.jsonl and the policy plans into Postgres.

Usage: python scripts/seed_db.py            (uses DATABASE_URL from .env / environment)
       python scripts/seed_db.py --reset    (truncate tables first)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "data" / "seed"
sys.path.insert(0, str(Path(__file__).parent))
from policy_wording import PLAN_NAMES, POLICY_VERSION

TABLES = {  # file -> (table, columns) in load order (respects foreign keys)
    "customers": ("customers", ["customer_id", "full_name", "email", "phone", "state", "date_of_birth"]),
    "vehicles": ("vehicles", ["vin", "customer_id", "make", "model", "year", "market_value"]),
    "policies": ("policies", ["policy_number", "customer_id", "vin", "plan_code", "effective_date",
                              "expiration_date", "status", "cancelled_date", "collision_deductible",
                              "comprehensive_deductible", "liability_limit", "rental_daily_limit", "annual_premium"]),
    "claims": ("claims", ["claim_id", "policy_number", "incident_date", "reported_date", "incident_type",
                          "incident_state", "description", "police_report", "claimed_amount", "rental_days"]),
    "line_items": ("claim_line_items", ["claim_id", "category", "description", "quantity", "unit_price"]),
    "eval_labels": ("eval_labels", ["claim_id", "scenario", "expected_decision", "expected_payout",
                                    "needs_human_review", "is_fraud", "true_vehicle_use", "reason", "in_golden_set",
                                    "eval_set"]),
}


def rows(name: str):
    with open(SEED / f"{name}.jsonl") as f:
        for line in f:
            yield json.loads(line)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--if-empty", action="store_true", help="skip if data is already loaded (safe on every start)")
    a = ap.parse_args()
    url = os.environ.get("DATABASE_URL", "postgresql://claimpilot:claimpilot@localhost:5432/claimpilot")

    with psycopg.connect(url) as conn, conn.cursor() as cur:
        if a.if_empty and cur.execute("SELECT count(*) FROM customers").fetchone()[0] > 0:
            print("database already seeded, skipping")
            return
        if a.reset:
            cur.execute("TRUNCATE policy_plans, customers RESTART IDENTITY CASCADE")
        for code, name in PLAN_NAMES.items():
            cur.execute("INSERT INTO policy_plans VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        (code, name, f"data/policies/{code}.pdf", POLICY_VERSION))
        for fname, (table, cols) in TABLES.items():
            with cur.copy(f"COPY {table} ({', '.join(cols)}) FROM STDIN") as cp:
                n = 0
                for r in rows(fname):
                    cp.write_row([r.get(c) for c in cols])
                    n += 1
            print(f"{table:18} {n:>5} rows")
        conn.commit()


if __name__ == "__main__":
    main()
