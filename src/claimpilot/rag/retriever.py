"""Hybrid retrieval over policy wording: pgvector cosine + Postgres full-text, fused with
Reciprocal Rank Fusion (RRF). Always filtered to the claimant's plan, so the agent can never
cite another plan's coverage.
"""
from __future__ import annotations

from pydantic import BaseModel

from ..db import connection
from .embeddings import Embedder, get_embedder

RRF_K = 60
CANDIDATES = 10
# Weighted RRF: the offline hashing embedder is lexical-only and noisy, so it gets a small vote.
# Real semantic embeddings (OpenAI) get full weight.
VECTOR_WEIGHT = {"hashing-v1": 0.3}

# Customers say "Uber" and "hail"; the policy says "rideshare use" and "comprehensive".
# Expanding lay terms into policy vocabulary fixes most keyword misses at zero cost.
GLOSSARY = {
    ("uber", "lyft", "rideshare", "rider", "passenger"): "rideshare use exclusion endorsement",
    ("doordash", "instacart", "delivery", "deliveries", "courier", "grubhub"): "commercial use exclusion",
    ("track", "racing", "race", "autocross", "speed"): "racing exclusion",
    ("hail", "flood", "storm", "tree", "vandal", "keyed", "deer", "animal", "fire"): "comprehensive not caused by collision",
    ("windshield", "window", "glass"): "glass breakage deductible",
    ("crash", "hit", "accident", "pole", "rear-ended", "fender"): "collision",
    ("stolen", "theft", "steal"): "theft police report",
    ("rental", "rent", "loaner"): "rental reimbursement",
    ("fix", "repair", "my car", "own car"): "damage to your covered auto",
    ("worth", "totaled", "total"): "actual cash value total loss limit",
    ("report", "deadline", "how long"): "duties after a loss report within 30 days",
}


def expand_query(query: str) -> str:
    q = query.lower()
    extra = [terms for keys, terms in GLOSSARY.items() if any(k in q for k in keys)]
    return query if not extra else f"{query} {' '.join(extra)}"


class PolicyPassage(BaseModel):
    plan_code: str
    section: str
    page: int | None
    content: str
    score: float

    @property
    def citation(self) -> str:
        return f"{self.plan_code} policy > {self.section} (p.{self.page})"


def search_policy(plan_code: str, query: str, k: int = 4, embedder: Embedder | None = None) -> list[PolicyPassage]:
    embedder = embedder or get_embedder()
    query = expand_query(query)
    qvec = str(embedder.embed([query])[0])
    with connection() as conn:
        # make sure the query embedding matches the stored model
        stored = conn.execute("SELECT embedding_model FROM policy_chunks WHERE plan_code=%s LIMIT 1",
                              (plan_code,)).fetchone()
        if not stored:
            raise LookupError(f"no policy chunks for plan {plan_code}; run scripts/ingest_policies.py")
        if stored["embedding_model"] != embedder.name:
            raise RuntimeError(f"index built with {stored['embedding_model']}, query uses {embedder.name}")

        rows = conn.execute(
            """
            WITH vec AS (
                SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY embedding <=> %(q)s::vector) AS r
                FROM policy_chunks WHERE plan_code = %(plan)s
                ORDER BY embedding <=> %(q)s::vector LIMIT %(n)s
            ), kw AS (
                SELECT chunk_id, ROW_NUMBER() OVER (
                         ORDER BY ts_rank_cd(content_tsv, websearch_to_tsquery('english', %(text)s)) DESC) AS r
                FROM policy_chunks
                WHERE plan_code = %(plan)s
                  AND content_tsv @@ websearch_to_tsquery('english', %(text)s)
                LIMIT %(n)s
            ), kw_or AS (   -- OR-semantics fallback so long natural-language questions still match
                SELECT chunk_id, ROW_NUMBER() OVER (
                         ORDER BY ts_rank(content_tsv, to_tsquery('english', %(orq)s), 2) DESC) AS r  -- 2 = divide by length
                FROM policy_chunks
                WHERE plan_code = %(plan)s AND content_tsv @@ to_tsquery('english', %(orq)s)
                LIMIT %(n)s
            ), fused AS (
                SELECT chunk_id, SUM(w / (%(k)s + r)) AS score FROM (
                    SELECT chunk_id, r, %(vw)s::float AS w FROM vec
                    UNION ALL SELECT chunk_id, r, 1.0 FROM kw
                    UNION ALL SELECT chunk_id, r, 1.0 FROM kw_or
                ) u GROUP BY chunk_id
            )
            SELECT c.plan_code, c.section, c.page, c.content, f.score
            FROM fused f JOIN policy_chunks c USING (chunk_id)
            ORDER BY f.score DESC LIMIT %(top)s
            """,
            dict(q=qvec, plan=plan_code, text=query, orq=_or_query(query), n=CANDIDATES, k=RRF_K, top=k,
                 vw=VECTOR_WEIGHT.get(embedder.name, 1.0)),
        ).fetchall()
    return [PolicyPassage(**r) for r in rows]


def _or_query(text: str) -> str:
    words = [w for w in "".join(ch if ch.isalnum() else " " for ch in text.lower()).split() if len(w) > 2]
    return " | ".join(words) or "policy"
