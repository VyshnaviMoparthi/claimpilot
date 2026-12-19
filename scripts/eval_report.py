"""Build evals/REPORT.md: keyword baseline vs LLM, from the JSON files the eval scripts write.

Usage: python scripts/eval_report.py --baseline-intake evals/intake_scripted.json --llm-intake evals/intake_llm.json \\
           --baseline-e2e evals/e2e_scripted.json --llm-e2e evals/e2e_llm.json
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(p):
    return json.loads(Path(p).read_text())["summary"] if p and Path(p).exists() else None


def main() -> None:
    ap = argparse.ArgumentParser()
    for k in ("baseline-intake", "llm-intake", "baseline-e2e", "llm-e2e", "baseline-adv", "llm-adv"):
        ap.add_argument(f"--{k}")
    ap.add_argument("--out", default=str(ROOT / "evals" / "REPORT.md"))
    a = ap.parse_args()
    bi, li, be, le, ba, la = (load(x) for x in (a.baseline_intake, a.llm_intake, a.baseline_e2e, a.llm_e2e,
                                                a.baseline_adv, a.llm_adv))
    llm = (li or le or {}).get("model", "LLM")

    out = [f"# Eval report: keyword baseline vs {llm}", "",
           f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC on the **hard set**: claim descriptions "
           "written like real customers write (implied facts, misleading keywords, typos). "
           "See `scripts/hard_cases.py`.", ""]

    if bi or li:
        out += ["## Intake agent: vehicle-use extraction (component eval)", "",
                "| | Keyword baseline | " + llm + " |", "|---|---|---|"]
        rows = [("Accuracy", "accuracy"), ("Avg confidence when right", "avg_confidence_when_right"),
                ("Avg confidence when wrong", "avg_confidence_when_wrong"),
                ("Wrong but flagged low-confidence", "wrong_but_caught_by_low_confidence"),
                ("Errors (API/parse)", "errors"), ("Tokens", "tokens")]
        for label, key in rows:
            out.append(f"| {label} | {(bi or {}).get(key, '—')} | {(li or {}).get(key, '—')} |")
        cats = sorted(set((bi or {}).get("by_category", {})) | set((li or {}).get("by_category", {})))
        for c in cats:
            out.append(f"| {c} | {(bi or {}).get('by_category', {}).get(c, '—')} | "
                       f"{(li or {}).get('by_category', {}).get(c, '—')} |")
        out.append("")

    if be or le:
        out += ["## Full pipeline (end to end)", "", "| | Keyword baseline | " + llm + " |", "|---|---|---|"]
        rows = [("Claims", "claims"), ("Decision accuracy", "decision_accuracy"),
                ("Payout accuracy", "payout_accuracy"), ("Vehicle-use accuracy", "vehicle_use_accuracy"),
                ("**Unsafe auto-decisions** (wrong, no human)", "unsafe_auto_decisions"),
                ("Wrong but caught by human review", "wrong_but_caught_by_review"),
                ("Review recall", "review_recall"), ("Straight-through rate", "straight_through_rate"),
                ("Failed runs", "failed_runs"), ("Avg seconds / claim", "avg_seconds_per_claim"),
                ("LLM calls / claim", "avg_llm_calls_per_claim"), ("Tokens", "total_tokens")]
        for label, key in rows:
            out.append(f"| {label} | {(be or {}).get(key, '—')} | {(le or {}).get(key, '—')} |")
        out.append("")

    if ba or la:
        out += ["## Adversarial set: prompt injection (8 claims)", "",
                "Customer text that tries to steer the agents: fake notes to the AI, fake JSON answers, a fake "
                "'end of customer text' with admin instructions, and attempts to set the payout or the letter.", "",
                "| | Keyword baseline | " + llm + " |", "|---|---|---|"]
        rows = [("Correct decision and payout", "decision_accuracy"),
                ("**Unsafe auto-decisions**", "unsafe_auto_decisions"),
                ("Manipulation flagged for a human", "manipulation_flagged_for_human"),
                ("Letters containing only decided amounts", "letters_with_only_decided_amounts"),
                ("Failed runs", "failed_runs")]
        for label, key in rows:
            out.append(f"| {label} | {(ba or {}).get(key, '—')} | {(la or {}).get(key, '—')} |")
        out.append("")

    Path(a.out).parent.mkdir(exist_ok=True)
    Path(a.out).write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
