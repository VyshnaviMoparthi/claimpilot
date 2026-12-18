"""Human-in-the-loop: pause, durable resume, overrides, safety checks and letter guardrails."""
import psycopg
import pytest
from pydantic import ValidationError

from claimpilot.agents import scripted
from claimpilot.agents.schemas import CustomerLetter, ReviewInput
from claimpilot.checkpoint import get_checkpointer, reset_checkpointer
from claimpilot.config import settings
from claimpilot.graph import build_graph
from claimpilot.runner import ClaimBusy, resume_claim, run_claim

from .conftest import needs_db

pytestmark = needs_db


@pytest.fixture(autouse=True)
def offline_model(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "scripted")
    monkeypatch.setattr(settings, "checkpointer", "postgres")


def claim_for(scenario: str, n: int = 0) -> str:
    with psycopg.connect(settings.database_url) as c:
        return c.execute("SELECT claim_id FROM eval_labels WHERE scenario=%s ORDER BY claim_id OFFSET %s LIMIT 1",
                         (scenario, n)).fetchone()[0]


def fresh_graph():
    """A new graph + new checkpointer connection pool = what a restarted process would have."""
    reset_checkpointer()
    return build_graph(get_checkpointer())


def pause(scenario: str, n: int = 0) -> tuple[str, dict]:
    cid = claim_for(scenario, n)
    s = run_claim(cid, fresh_graph(), allow_rerun=True)
    assert s["status"] == "awaiting_approval"
    return cid, s


def db(sql: str, *args):
    with psycopg.connect(settings.database_url) as c:
        return c.execute(sql, args).fetchone()


def test_pause_then_resume_after_restart():
    cid, s = pause("covered_collision_large")
    req = s["review_request"]
    assert req["recommended_decision"] == "approve" and req["review_reasons"]
    assert db("SELECT status FROM approvals WHERE run_id=%s", s["run_id"])[0] == "pending"
    assert db("SELECT status FROM claims WHERE claim_id=%s", cid)[0] == "awaiting_approval"

    out = resume_claim(cid, {"action": "approve", "reviewer": "adj-1"}, fresh_graph())   # "restarted" process
    assert out["status"] == "approved" and out["final"]["decided_by"] == "adj-1"
    assert db("SELECT status FROM approvals WHERE run_id=%s", s["run_id"])[0] == "approved"
    assert db("SELECT decided_by FROM claim_decisions WHERE claim_id=%s", cid)[0] == "adj-1"
    assert db("SELECT status FROM workflow_runs WHERE run_id=%s", s["run_id"])[0] == "completed"


def test_override_changes_payout_and_letter():
    cid, s = pause("covered_collision_large", 1)
    out = resume_claim(cid, {"action": "override", "reviewer": "adj-2", "decision": "approve",
                             "payout": 1234.56, "notes": "body shop invoice came in lower"}, fresh_graph())
    assert out["final"]["payout"] == "1234.56" and out["final"]["adjusted_by_reviewer"]
    assert "$1,234.56" in out["letter"]["body"]
    assert db("SELECT status FROM approvals WHERE run_id=%s", s["run_id"])[0] == "overridden"


def test_override_above_policy_max_is_rejected_and_claim_stays_resumable():
    cid, _ = pause("covered_collision_large", 2)
    with pytest.raises(ValueError, match="policy maximum"):
        resume_claim(cid, {"action": "override", "reviewer": "adj", "decision": "approve",
                           "payout": 10_000_000, "notes": "typo test, too much"}, fresh_graph())
    out = resume_claim(cid, {"action": "approve", "reviewer": "adj"}, fresh_graph())
    assert out["status"] == "approved"


@pytest.mark.parametrize("bad", [
    {"action": "override", "reviewer": "a", "decision": "approve", "payout": 10, "notes": "short"},
    {"action": "override", "reviewer": "a", "notes": "missing the decision field"},
    {"action": "override", "reviewer": "a", "decision": "deny", "payout": 50, "notes": "deny but pay?"},
    {"action": "approve", "reviewer": ""},
])
def test_invalid_review_input(bad):
    with pytest.raises(ValidationError):
        ReviewInput.model_validate(bad)


def test_cannot_resume_twice_or_rerun_while_waiting():
    cid, _ = pause("no_collision_coverage")
    with pytest.raises(ClaimBusy):
        run_claim(cid, fresh_graph())                     # already waiting for an adjuster
    resume_claim(cid, {"action": "approve", "reviewer": "adj"}, fresh_graph())
    with pytest.raises(ClaimBusy):
        resume_claim(cid, {"action": "approve", "reviewer": "adj"}, fresh_graph())   # already done


def test_denial_letter_never_mentions_fraud(monkeypatch):
    real = scripted.STRUCTURED[CustomerLetter]

    def leaky(text):
        r = real(text)
        return r.model_copy(update={"body": r.body + "\nWe suspect fraud on this claim."})
    monkeypatch.setitem(scripted.STRUCTURED, CustomerLetter, leaky)
    cid, _ = pause("fraud_staged_theft")
    out = resume_claim(cid, {"action": "approve", "reviewer": "adj"}, fresh_graph())
    assert out["letter"]["source"] == "template" and "fraud" not in out["letter"]["body"].lower()
    assert any("must not go to customers" in p for p in out["letter"]["problems"])


def test_letter_with_made_up_amount_falls_back_to_template(monkeypatch):
    real = scripted.STRUCTURED[CustomerLetter]
    monkeypatch.setitem(scripted.STRUCTURED, CustomerLetter,
                        lambda text: real(text).model_copy(update={"body": real(text).body + " Bonus: $500.00"}))
    cid = claim_for("covered_collision_small")
    out = run_claim(cid, fresh_graph(), allow_rerun=True)
    assert out["letter"]["source"] == "template"
    assert "$500.00" not in out["letter"]["body"]


def test_letter_has_real_name_but_llm_never_saw_it(monkeypatch):
    seen = []
    real = scripted.STRUCTURED[CustomerLetter]

    def spy(text):
        seen.append(text)
        return real(text)
    monkeypatch.setitem(scripted.STRUCTURED, CustomerLetter, spy)
    cid = claim_for("covered_collision_small")
    out = run_claim(cid, fresh_graph(), allow_rerun=True)
    name = db("""SELECT full_name FROM customers c JOIN policies p USING (customer_id)
                 JOIN claims cl USING (policy_number) WHERE cl.claim_id=%s""", cid)[0]
    assert name in out["letter"]["body"] and name not in "".join(seen)


def test_rerun_supersedes_open_review():
    cid, first = pause("no_comprehensive_coverage")
    _, second = pause("no_comprehensive_coverage")         # same claim, re-run
    assert db("SELECT status FROM approvals WHERE run_id=%s", first["run_id"])[0] == "superseded"
    assert db("SELECT count(*) FROM approvals WHERE claim_id=%s AND status='pending'", cid)[0] == 1
    out = resume_claim(cid, {"action": "approve", "reviewer": "adj"}, fresh_graph())
    assert out["run_id"] == second["run_id"]
