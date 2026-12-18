"""End-to-end eval: run claims through the full agent graph and compare with ground truth.

Usage:
  python scripts/eval_graph.py                 # golden set (50 claims)
  python scripts/eval_graph.py --all           # all 300
  python scripts/eval_graph.py --limit 10      # quick smoke test (useful on free-tier rate limits)

Metrics
  decision accuracy        approve/deny matches label
  payout accuracy          exact payout match
  vehicle-use extraction   intake agent vs hidden true vehicle use   <- the LLM's real job
  review recall            claims that need a human were sent to one (safety: should be 100%)
  straight-through rate    share of claims finished with no human (efficiency)
  fraud recall             fraud claims flagged
"""
import argparse
import json
import sys
import time
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from claimpilot.db import connection
from claimpilot.llm import model_name
from claimpilot.runner import get_graph, run_claim


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sleep", type=float, default=0, help="seconds between claims (free-tier rate limits)")
    ap.add_argument("--out", default=str(ROOT / "evals" / "last_run.json"))
    a = ap.parse_args()

    where = "" if a.all else "WHERE in_golden_set"
    with connection() as conn:
        labels = conn.execute(f"SELECT * FROM eval_labels {where} ORDER BY claim_id").fetchall()
    labels = labels[: a.limit] if a.limit else labels

    graph = get_graph()
    rows = []
    for i, lab in enumerate(labels, 1):
        start = time.perf_counter()
        try:
            s = run_claim(lab["claim_id"], graph, allow_rerun=True)
            d = s["decision"]
            rows.append(dict(
                claim_id=lab["claim_id"], scenario=lab["scenario"], ok=True, run_id=s["run_id"],
                decision_ok=d["decision"] == lab["expected_decision"],
                payout_ok=abs(Decimal(d["payout"]) - lab["expected_payout"]) < Decimal("0.01"),
                use_ok=s["intake"]["vehicle_use"] == lab["true_vehicle_use"],
                needs_review=lab["needs_human_review"], sent_to_review=d["needs_review"],
                is_fraud=lab["is_fraud"], fraud_flagged=bool(s.get("fraud", {}).get("flagged")),
                review_reasons=d["review_reasons"], seconds=round(time.perf_counter() - start, 2)))
        except Exception as e:  # noqa: BLE001
            rows.append(dict(claim_id=lab["claim_id"], scenario=lab["scenario"], ok=False, error=str(e)))
        print(f"\r{i}/{len(labels)}", end="", flush=True)
        if a.sleep and i < len(labels):
            time.sleep(a.sleep)
    print()

    ok = [r for r in rows if r["ok"]]
    n = len(ok) or 1

    def pct(xs):
        return f"{sum(xs)}/{len(xs)} ({sum(xs) / max(len(xs), 1):.0%})"

    with connection() as conn:
        usage = conn.execute(
            "SELECT coalesce(sum(total_tokens),0) tokens, coalesce(sum(total_cost_usd),0) cost "
            "FROM workflow_runs WHERE run_id = ANY(%s::uuid[])", ([r["run_id"] for r in ok],)).fetchone()

    summary = {
        "model": model_name(), "claims": len(rows), "failed_runs": len(rows) - len(ok),
        "decision_accuracy": pct([r["decision_ok"] for r in ok]),
        "payout_accuracy": pct([r["payout_ok"] for r in ok]),
        "vehicle_use_accuracy": pct([r["use_ok"] for r in ok]),
        "review_recall": pct([r["sent_to_review"] for r in ok if r["needs_review"]]),
        "straight_through_rate": f"{sum(not r['sent_to_review'] for r in ok) / n:.0%}",
        "fraud_recall": pct([r["fraud_flagged"] for r in ok if r["is_fraud"]]),
        "avg_seconds_per_claim": round(sum(r["seconds"] for r in ok) / n, 2),
        "total_tokens": int(usage["tokens"]), "total_cost_usd": float(usage["cost"]),
    }
    print(json.dumps(summary, indent=2))
    misses = [r for r in ok if not (r["decision_ok"] and r["payout_ok"] and r["use_ok"])]
    for r in misses[:15]:
        print(f"  MISS {r['claim_id']} {r['scenario']}: decision_ok={r['decision_ok']} "
              f"payout_ok={r['payout_ok']} use_ok={r['use_ok']}")
    for r in [r for r in rows if not r["ok"]][:5]:
        print(f"  FAILED {r['claim_id']}: {r['error']}")

    Path(a.out).parent.mkdir(exist_ok=True)
    Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, default=str))


if __name__ == "__main__":
    main()
