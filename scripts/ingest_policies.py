"""Chunk + embed the policy PDFs into policy_chunks.

Usage: python scripts/ingest_policies.py [--force]
Uses OpenAI embeddings when OPENAI_API_KEY is set, else the offline hashing embedder.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).parent))

from policy_wording import PLAN_NAMES

from claimpilot.rag.embeddings import get_embedder
from claimpilot.rag.ingest import ingest_plan

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    emb = get_embedder()
    print("embedder:", emb.name)
    for code, name in PLAN_NAMES.items():
        n = ingest_plan(code, name, ROOT / "data" / "policies" / f"{code}.pdf", emb, force=a.force)
        print(f"{code:9} {'unchanged' if n == 0 else f'{n} chunks'}")
