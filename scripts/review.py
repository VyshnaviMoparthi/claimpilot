"""Adjuster CLI for claims waiting on human review (step 6 adds a web dashboard).

  python scripts/review.py list
  python scripts/review.py show CLM-000006
  python scripts/review.py approve CLM-000006 --reviewer vyshnavi --notes "agree"
  python scripts/review.py override CLM-000123 --reviewer vyshnavi --decision approve --payout 1500 \\
      --notes "shop invoice lower than estimate"
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from claimpilot import audit
from claimpilot.db import connection
from claimpilot.runner import resume_claim


def cmd_list(_):
    rows = audit.pending_approvals()
    if not rows:
        print("No claims waiting for review.")
    for r in rows:
        print(f"{r['claim_id']}  {r['incident_type']:10} recommend {r['recommended_decision']:7} "
              f"${r['recommended_payout']:>10,.2f}   why: {r['reason_for_review']}")


def cmd_show(a):
    with connection() as conn:
        appr = conn.execute("SELECT * FROM approvals WHERE claim_id=%s ORDER BY requested_at DESC LIMIT 1",
                            (a.claim_id,)).fetchone()
        if not appr:
            sys.exit(f"no review request for {a.claim_id}")
        steps = conn.execute("SELECT agent_name, reasoning FROM agent_steps WHERE run_id=%s ORDER BY step_id",
                             (appr["run_id"],)).fetchall()
        desc = conn.execute("SELECT description FROM claims WHERE claim_id=%s", (a.claim_id,)).fetchone()
    print(f"{a.claim_id}  status: {appr['status']}\n  \"{desc['description']}\"\n")
    for s in steps:
        if s["agent_name"] != "supervisor":
            print(f"  {s['agent_name']:12} {s['reasoning']}")
    print(f"\n  Recommendation: {appr['recommended_decision']} ${appr['recommended_payout']:,.2f}")
    print(f"  Needs review because: {appr['reason_for_review']}")


def _resume(a, review: dict):
    s = resume_claim(a.claim_id, review)
    f = s["final"]
    print(f"{a.claim_id}: {s['status'].upper()} ${f['payout']} by {f['decided_by']} (letter: {s['letter']['source']})\n")
    print(s["letter"]["subject"] + "\n\n" + s["letter"]["body"])


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("show")
    p.add_argument("claim_id")
    p = sub.add_parser("approve")
    p.add_argument("claim_id")
    p.add_argument("--reviewer", required=True)
    p.add_argument("--notes", default="")
    p = sub.add_parser("override")
    p.add_argument("claim_id")
    p.add_argument("--reviewer", required=True)
    p.add_argument("--decision", choices=["approve", "deny"], required=True)
    p.add_argument("--payout", type=float)
    p.add_argument("--notes", required=True)
    a = ap.parse_args()

    if a.cmd == "list":
        cmd_list(a)
    elif a.cmd == "show":
        cmd_show(a)
    elif a.cmd == "approve":
        _resume(a, {"action": "approve", "reviewer": a.reviewer, "notes": a.notes})
    else:
        _resume(a, {"action": "override", "reviewer": a.reviewer, "decision": a.decision,
                    "payout": a.payout, "notes": a.notes})


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001 - show a clean message to the adjuster
        sys.exit(f"error: {e}")
