"""Evaluate the step-3 tools on their own, before any LLM is involved.

1. RAG:      hit@3 — does the right policy section come back for each question?
2. Fraud:    precision / recall of `flagged` vs eval_labels.is_fraud (all 300 claims)
3. Estimate: decision + payout match vs eval_labels, using the TRUE vehicle use
             (isolates the tool; step 7 measures the agent's extraction too)

Usage: python scripts/eval_tools.py
"""
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from claimpilot.db import connection
from claimpilot.domain.models import VehicleUse
from claimpilot.estimate.checker import check_estimate
from claimpilot.fraud.scorer import score_claim
from claimpilot.rag.retriever import search_policy

# (plan, question, expected section)
RAG_CASES = [
    ("STANDARD", "Is my car covered if I was driving for Uber?", "Exclusions"),
    ("PREMIUM", "Does the policy cover rideshare driving with a passenger?", "Rideshare Endorsement"),
    ("PREMIUM", "How many days of rental car will you pay for?", "Part E - Rental Reimbursement"),
    ("STANDARD", "Do you pay for a rental car while my car is in the shop?", "Coverage Not Included"),
    ("BASIC", "Will you fix my car after I crash into a pole?", "Coverage Not Included"),
    ("STANDARD", "What deductible applies when I hit another car?", "Part D - Collision Coverage"),
    ("STANDARD", "Is hail damage covered?", "Part D - Comprehensive Coverage"),
    ("PREMIUM", "Do I pay a deductible to replace a cracked windshield?", "Part D - Full Glass Coverage"),
    ("STANDARD", "How long do I have to report an accident?", "Duties After a Loss"),
    ("PREMIUM", "My car was stolen, do I need a police report?", "Duties After a Loss"),
    ("STANDARD", "What happens if repairs cost more than the car is worth?", "Limit of Liability for Your Auto"),
    ("PREMIUM", "Are DoorDash delivery trips covered?", "Exclusions"),
    ("STANDARD", "Is damage at a track day racing event covered?", "Exclusions"),
    ("BASIC", "Does liability pay for the other driver's car?", "Part A - Liability Coverage"),
    ("STANDARD", "What does actual cash value mean?", "Definitions"),
]


def eval_rag() -> None:
    hits = 0
    for plan, q, expected in RAG_CASES:
        got = [p.section for p in search_policy(plan, q, k=3)]
        ok = expected in got
        hits += ok
        if not ok:
            print(f"  MISS [{plan}] {q!r}: expected {expected!r}, got {got}")
    print(f"RAG hit@3: {hits}/{len(RAG_CASES)} = {hits / len(RAG_CASES):.0%}")


def labels() -> list[dict]:
    with connection() as conn:
        return conn.execute("SELECT * FROM eval_labels ORDER BY claim_id").fetchall()


def eval_fraud(rows: list[dict]) -> dict[str, list[str]]:
    tp = fp = fn = tn = 0
    dup_map: dict[str, list[str]] = {}
    flagged_by_scenario = Counter()
    for r in rows:
        a = score_claim(r["claim_id"])
        dup_map[r["claim_id"]] = a.duplicate_of
        if a.flagged:
            flagged_by_scenario[r["scenario"]] += 1
        if a.flagged and r["is_fraud"]:
            tp += 1
        elif a.flagged:
            fp += 1
        elif r["is_fraud"]:
            fn += 1
        else:
            tn += 1
    prec = tp / (tp + fp) if tp + fp else 0
    rec = tp / (tp + fn) if tp + fn else 0
    print(f"Fraud: precision {prec:.0%}  recall {rec:.0%}  (tp={tp} fp={fp} fn={fn} tn={tn})")
    print(f"  flagged by scenario: {dict(flagged_by_scenario)}")
    return dup_map


def eval_estimate(rows: list[dict], dup_map: dict[str, list[str]]) -> None:
    dec_ok = pay_ok = 0
    for r in rows:
        rep = check_estimate(r["claim_id"], VehicleUse(r["true_vehicle_use"]), bool(dup_map[r["claim_id"]]))
        d = rep.rule_result.decision.value == r["expected_decision"]
        p = abs(rep.rule_result.payout - Decimal(r["expected_payout"])) < Decimal("0.01")
        dec_ok += d
        pay_ok += p
        if not (d and p):
            print(f"  MISMATCH {r['claim_id']} {r['scenario']}: got {rep.rule_result.decision.value} "
                  f"${rep.rule_result.payout}, expected {r['expected_decision']} ${r['expected_payout']}")
    n = len(rows)
    print(f"Estimate: decision {dec_ok}/{n}  payout {pay_ok}/{n}")


if __name__ == "__main__":
    eval_rag()
    rows = labels()
    dups = eval_fraud(rows)
    eval_estimate(rows, dups)
