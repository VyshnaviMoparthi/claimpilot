from pathlib import Path

from claimpilot.rag.embeddings import HashingEmbedder
from claimpilot.rag.ingest import chunk_pdf
from claimpilot.rag.retriever import expand_query

PDFS = Path(__file__).resolve().parents[1] / "data" / "policies"


def test_sections_detected_from_pdf():
    sections = [c.section for c in chunk_pdf(PDFS / "PREMIUM.pdf")]
    assert sections[0] == "Definitions"
    for s in ["Exclusions", "Duties After a Loss", "Rideshare Endorsement", "Part E - Rental Reimbursement"]:
        assert s in sections


def test_basic_plan_has_no_collision_section():
    sections = {c.section for c in chunk_pdf(PDFS / "BASIC.pdf")}
    assert "Part D - Collision Coverage" not in sections and "Coverage Not Included" in sections


def test_hashing_embedder_is_deterministic_and_normalized():
    e = HashingEmbedder()
    a, b = e.embed(["rental car coverage", "rental car coverage"])
    assert a == b and abs(sum(x * x for x in a) - 1) < 1e-6 and len(a) == 1536


def test_glossary_expansion():
    assert "commercial use" in expand_query("I was doing DoorDash")
    assert expand_query("nothing relevant here") == "nothing relevant here"
