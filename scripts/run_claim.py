"""Run one claim through the agent graph and print what each agent did.

Usage: python scripts/run_claim.py CLM-000001
"""
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from claimpilot.llm import model_name
from claimpilot.runner import run_claim

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    if len(sys.argv) != 2:
        sys.exit("usage: python scripts/run_claim.py CLM-000001")
    s = run_claim(sys.argv[1])
    c, i, d = s["claim"], s["intake"], s["decision"]
    print(f"\n{c['claim_id']}  ({model_name()})  run {s['run_id']}")
    print(f"  \"{c['description']}\"\n")
    print(f"INTAKE     use={i['vehicle_use']} ({i['confidence']:.0%}) evidence: {i['vehicle_use_evidence']}")
    for p in s["plan_history"]:
        g = f"  [guardrails: {'; '.join(p['guardrails'])}]" if p["guardrails"] else ""
        print(f"SUPERVISOR round {p['round']}: {p['next'] or 'decide'} ({p['source']}) - {p['rationale']}{g}")
    if cov := s.get("coverage"):
        print(f"COVERAGE   covered={cov['covered']} {cov['explanation']}")
        for cite in cov["citations"]:
            print(f"           cites: {cite}")
    if f := s.get("fraud"):
        print(f"FRAUD      risk={f['risk_level']} flagged={f['flagged']} {f['notes']}")
    if e := s.get("estimate"):
        print(f"ESTIMATE   {e['notes']}")
    for err in s.get("errors", []):
        print(f"ERROR      {err['agent']}: {err['error']}")
    print(f"\nDECISION   {d['decision'].upper()} ${d['payout']}  reasons={d['rule_reasons']}")
    print(f"STATUS     {d['status']}" + (f"  -> human review: {'; '.join(d['review_reasons'])}"
                                         if d["needs_review"] else "  (straight-through)"))
