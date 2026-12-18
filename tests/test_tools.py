"""Integration tests: tools against the seeded database."""
import psycopg
import pytest

from claimpilot.config import settings
from claimpilot.tools import (
    check_estimate,
    get_claim_details,
    get_claim_history,
    score_fraud,
    search_policy_wording,
)

from .conftest import needs_db

pytestmark = needs_db


def claim_for(scenario: str) -> str:
    with psycopg.connect(settings.database_url) as c:
        return c.execute("SELECT claim_id FROM eval_labels WHERE scenario=%s ORDER BY claim_id LIMIT 1",
                         (scenario,)).fetchone()[0]


def test_unknown_claim_returns_error_not_exception():
    assert "error" in get_claim_details.invoke({"claim_id": "CLM-NOPE"})


def test_policy_search_is_filtered_to_plan_and_cites():
    out = search_policy_wording.invoke({"plan_code": "BASIC", "question": "is rental car covered?"})
    assert out["passages"]
    assert all(p["citation"].startswith("BASIC policy >") for p in out["passages"])


@pytest.mark.parametrize("plan,question,section", [
    ("STANDARD", "I was driving for Lyft, am I covered?", "Exclusions"),
    ("PREMIUM", "windshield crack deductible", "Part D - Full Glass Coverage"),
])
def test_policy_search_finds_section(plan, question, section):
    out = search_policy_wording.invoke({"plan_code": plan, "question": question})
    assert any(section in p["citation"] for p in out["passages"])


def test_duplicate_claim_is_flagged():
    cid = claim_for("duplicate_claim")
    a = score_fraud.invoke({"claim_id": cid})
    assert a["flagged"] and a["duplicate_of"]
    assert get_claim_history.invoke({"claim_id": cid})["duplicates"]


def test_new_policy_legit_claim_not_flagged():
    a = score_fraud.invoke({"claim_id": claim_for("new_policy_legit")})
    assert not a["flagged"]
    assert any(s["code"] == "NEW_POLICY" for s in a["signals"])


def test_estimate_uses_vehicle_use_from_agent():
    cid = claim_for("rideshare_standard_excluded")
    assert check_estimate.invoke({"claim_id": cid, "vehicle_use": "rideshare"})["rule_result"]["decision"] == "deny"
    assert check_estimate.invoke({"claim_id": cid, "vehicle_use": "personal"})["rule_result"]["decision"] == "approve"
