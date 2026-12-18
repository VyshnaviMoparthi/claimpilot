"""Render the policy wording for each plan to PDF (data/policies/<PLAN>.pdf).

Usage: python scripts/generate_policies.py
"""
from pathlib import Path

from policy_wording import PLAN_NAMES, POLICY_VERSION, plan_sections
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "policies"


def render(plan_code: str) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{plan_code}.pdf"
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(str(path), pagesize=LETTER, leftMargin=inch, rightMargin=inch,
                            title=PLAN_NAMES[plan_code], author="ClaimPilot Mutual (fictional)")
    story = [
        Paragraph("ClaimPilot Mutual Insurance Company", styles["Title"]),
        Paragraph(f"{PLAN_NAMES[plan_code]} &mdash; Policy Form {plan_code}-{POLICY_VERSION}", styles["Heading2"]),
        Paragraph("Fictional policy wording created for a portfolio project. Not a real insurance contract.",
                  styles["Italic"]),
        Spacer(1, 12),
    ]
    for title, body in plan_sections(plan_code):
        story.append(Paragraph(title, styles["Heading3"]))
        for para in body.split("\n"):
            story.append(Paragraph(para, styles["BodyText"]))
        story.append(Spacer(1, 6))
    doc.build(story)
    return path


if __name__ == "__main__":
    for plan in PLAN_NAMES:
        print("wrote", render(plan))
