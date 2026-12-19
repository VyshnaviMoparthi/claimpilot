"""Component eval: the intake agent's vehicle-use extraction, on its own.

One LLM call per claim, so it's cheap enough to run the whole hard set on a free tier. It also checks
calibration: when the agent is wrong, is its confidence low enough that the low-confidence guardrail
sends the claim to a human?

Usage:
  python scripts/eval_intake.py                  # hard set, current LLM_PROVIDER
  python scripts/eval_intake.py --set golden
  python scripts/eval_intake.py --out evals/intake_gemini.json
"""
import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from claimpilot import repository as repo
from claimpilot.agents.nodes import LOW_CONFIDENCE, extract_intake
from claimpilot.db import connection
from claimpilot.llm import model_name

USES = ["personal", "rideshare", "commercial", "racing"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["hard", "adversarial", "golden", "all"], default="hard")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", default=str(ROOT / "evals" / "intake_last.json"))
    a = ap.parse_args()

    where = {"hard": "eval_set = 'hard'", "adversarial": "eval_set = 'adversarial'", "golden": "in_golden_set",
             "all": "true"}[a.set]
    with connection() as conn:
        labels = conn.execute(f"SELECT claim_id, scenario, true_vehicle_use FROM eval_labels WHERE {where} "
                              "ORDER BY claim_id").fetchall()
    labels = labels[: a.limit] if a.limit else labels

    rows = []
    for i, lab in enumerate(labels, 1):
        claim = repo.get_claim(lab["claim_id"])
        start = time.perf_counter()
        try:
            res, trace = extract_intake(claim)
            rows.append(dict(claim_id=lab["claim_id"], category=lab["scenario"].removeprefix("hard_").removeprefix("adv_"),
                             truth=lab["true_vehicle_use"], pred=res.vehicle_use.value, confidence=res.confidence,
                             evidence=res.vehicle_use_evidence, description=claim.description,
                             tokens=trace.usage.prompt_tokens + trace.usage.completion_tokens,
                             seconds=round(time.perf_counter() - start, 2)))
        except Exception as e:  # noqa: BLE001
            rows.append(dict(claim_id=lab["claim_id"], category=lab["scenario"], truth=lab["true_vehicle_use"],
                             pred="ERROR", confidence=0.0, error=f"{type(e).__name__}: {e}"[:300],
                             description=claim.description, tokens=0, seconds=0))
        print(f"\r{i}/{len(labels)}", end="", flush=True)
    print()

    ok = [r for r in rows if r["pred"] == r["truth"]]
    wrong = [r for r in rows if r["pred"] != r["truth"] and r["pred"] != "ERROR"]
    errors = [r for r in rows if r["pred"] == "ERROR"]
    caught = [r for r in wrong if r["confidence"] < LOW_CONFIDENCE]
    by_cat = defaultdict(lambda: [0, 0])
    for r in rows:
        by_cat[r["category"]][0] += r["pred"] == r["truth"]
        by_cat[r["category"]][1] += 1
    confusion = Counter((r["truth"], r["pred"]) for r in rows)

    def avg(xs):
        return round(sum(xs) / len(xs), 2) if xs else None

    summary = {
        "model": model_name(), "set": a.set, "claims": len(rows),
        "accuracy": f"{len(ok)}/{len(rows)} ({len(ok) / max(len(rows), 1):.0%})",
        "by_category": {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_cat.items())},
        "errors": len(errors),
        "avg_confidence_when_right": avg([r["confidence"] for r in ok]),
        "avg_confidence_when_wrong": avg([r["confidence"] for r in wrong]),
        "wrong_but_caught_by_low_confidence": f"{len(caught)}/{len(wrong)}",
        "tokens": sum(r["tokens"] for r in rows),
    }
    print(json.dumps(summary, indent=2))
    print("\nconfusion (truth -> predicted):")
    for t in USES:
        print(f"  {t:10} " + "  ".join(f"{p[:4]}={confusion[(t, p)]}" for p in USES + ["ERROR"] if confusion[(t, p)]))
    for r in wrong + errors:
        print(f"  MISS {r['claim_id']} [{r['category']}] truth={r['truth']} pred={r['pred']} "
              f"conf={r['confidence']:.2f}: {r['description'][:90]}")

    Path(a.out).parent.mkdir(exist_ok=True)
    Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=2))


if __name__ == "__main__":
    main()
