"""Policy PDF -> sections -> chunks -> embeddings -> policy_chunks.

Sections are detected from font size (headings are larger than body text), so chunks never
cross section boundaries and every retrieved chunk carries a citation like
"Standard Auto Policy > Exclusions, p.1".

Idempotent: each PDF's SHA-256 is stored; unchanged documents are skipped, changed ones are
replaced in one transaction.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

from ..db import connection
from .embeddings import Embedder, get_embedder

BODY_SIZE = 10.0             # body text is 10pt
HEADING_MIN_SIZE = 11.5      # section headings: bold and larger than body (12pt)
SKIP_MIN_SIZE = 13.5         # document title / subtitle (14-18pt)
MAX_CHARS = 900              # long sections are split on numbered items / paragraphs


@dataclass
class Chunk:
    section: str
    page: int
    content: str


def _extract_sections(pdf_path: Path) -> list[tuple[str, int, str]]:
    """Return (section, first_page, text) in document order."""
    sections: list[tuple[str, int, list[str]]] = []
    current: tuple[str, int, list[str]] | None = None

    reader = PdfReader(str(pdf_path))
    for page_no, page in enumerate(reader.pages, start=1):
        pieces: list[tuple[float, bool, str]] = []

        def visit(text, cm, tm, font_dict, font_size, pieces=pieces):
            if text and text.strip():
                size = font_size * (tm[0] if tm and tm[0] else 1)
                bold = "Bold" in str((font_dict or {}).get("/BaseFont", ""))
                pieces.append((size, bold, text))

        page.extract_text(visitor_text=visit)
        for size, bold, text in pieces:
            text = text.strip()
            if size >= SKIP_MIN_SIZE:
                continue
            if bold and size >= HEADING_MIN_SIZE:
                current = (text, page_no, [])
                sections.append(current)
            elif current is not None:
                current[2].append(text)
    return [(s, p, " ".join(t).replace("\n", " ")) for s, p, t in sections]


def _split(text: str) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text]
    # split before numbered items "1. ", "2. " ... or on sentence ends
    parts = re.split(r"(?=\s\d+\.\s)|(?<=\.)\s+(?=[A-Z])", text)
    chunks, buf = [], ""
    for part in parts:
        if buf and len(buf) + len(part) > MAX_CHARS:
            chunks.append(buf.strip())
            buf = ""
        buf += part
    if buf.strip():
        chunks.append(buf.strip())
    return chunks


def chunk_pdf(pdf_path: Path) -> list[Chunk]:
    out = []
    for section, page, text in _extract_sections(pdf_path):
        text = re.sub(r"\s+", " ", text).strip()
        for piece in _split(text):
            out.append(Chunk(section=section, page=page, content=piece))
    return out


def ingest_plan(plan_code: str, plan_name: str, pdf_path: Path, embedder: Embedder | None = None,
                force: bool = False) -> int:
    embedder = embedder or get_embedder()
    sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    with connection() as conn:
        row = conn.execute("SELECT doc_sha256, embedding_model FROM policy_chunks WHERE plan_code=%s LIMIT 1",
                           (plan_code,)).fetchone()
        if row and row["doc_sha256"] == sha and row["embedding_model"] == embedder.name and not force:
            return 0

        chunks = chunk_pdf(pdf_path)
        if not chunks:
            raise ValueError(f"no text extracted from {pdf_path}")
        embed_texts = [f"{plan_name} | {c.section}\n{c.content}" for c in chunks]
        vectors = embedder.embed(embed_texts)

        with conn.transaction():
            conn.execute("DELETE FROM policy_chunks WHERE plan_code=%s", (plan_code,))
            with conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO policy_chunks (plan_code, section, page, chunk_index, content, embed_text,
                                                  embedding, embedding_model, doc_sha256)
                       VALUES (%s,%s,%s,%s,%s,%s,%s::vector,%s,%s)""",
                    [(plan_code, c.section, c.page, i, c.content, et, str(v), embedder.name, sha)
                     for i, (c, et, v) in enumerate(zip(chunks, embed_texts, vectors))])
    return len(chunks)
