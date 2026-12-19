"""API + worker tests: HTTP contract, idempotency, auth, and the Postgres job queue."""
import threading
import uuid
from datetime import date, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from claimpilot import audit, jobs
from claimpilot import worker as worker_mod
from claimpilot.api.app import app
from claimpilot.config import settings
from claimpilot.worker import Worker

from .conftest import needs_db

pytestmark = needs_db
client = TestClient(app)


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "scripted")
    monkeypatch.setattr(settings, "api_keys", "")
    monkeypatch.setattr(settings, "auth_disabled", True)
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "embedded_worker", False)
    with psycopg.connect(settings.database_url, autocommit=True) as c:   # no leftover jobs between tests
        c.execute("UPDATE claim_jobs SET status='failed', error='test cleanup' WHERE status IN ('queued','running')")


def sql(q: str, *args):
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        cur = c.execute(q, args)
        return cur.fetchone() if cur.description else None


def active_policy(plan="STANDARD") -> str:
    return sql("SELECT policy_number FROM policies WHERE plan_code=%s AND status='active' "
               "AND effective_date < now() - interval '60 days' ORDER BY 1 LIMIT 1", plan)[0]


def claim_body(**kw) -> dict:
    body = {"policy_number": active_policy(), "incident_date": str(date.today() - timedelta(days=3)),
            "incident_type": "collision", "incident_state": "TX", "police_report": True,
            "description": "Someone backed into my rear bumper in a parking lot.",
            "line_items": [{"category": "parts", "description": "bumper", "unit_price": 900},
                           {"category": "labor", "description": "labor", "quantity": 4, "unit_price": 95}]}
    return body | kw


def test_health_reveals_no_configuration():
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_no_keys_configured_fails_closed(monkeypatch):
    monkeypatch.setattr(settings, "auth_disabled", False)
    r = client.get("/api/metrics")
    assert r.status_code == 401 and "not configured" in r.text


def test_security_headers_and_csp():
    r = client.get("/")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp and "frame-ancestors 'none'" in csp
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert "<script>" not in r.text and 'style="' not in r.text                  # nothing inline for CSP to block
    assert client.get("/static/app.js").status_code == 200


def test_submit_is_idempotent_and_processed_by_worker():
    key = f"test-{uuid.uuid4()}"          # unique per run: the test must pass on a reused database too
    r1 = client.post("/api/claims", json=claim_body(), headers={"Idempotency-Key": key})
    r2 = client.post("/api/claims", json=claim_body(), headers={"Idempotency-Key": key})
    assert r1.status_code == 201 and r2.status_code == 200 and r2.json()["duplicate_submission"] is True
    cid = r1.json()["claim_id"]
    assert r2.json()["claim_id"] == cid and cid.startswith("CLM-5")
    assert sql("SELECT claimed_amount FROM claims WHERE claim_id=%s", cid)[0] == 1280   # computed from items

    job = Worker("test-worker").run_once()
    assert job["claim_id"] == cid and job["outcome"] in ("approved", "awaiting_approval")
    view = client.get(f"/api/claims/{cid}").json()
    assert view["job"]["status"] == "done" and view["steps"][0]["agent_name"] == "intake"


@pytest.mark.parametrize("change,msg", [
    ({"policy_number": "POL-NOPE"}, "not found"),
    ({"incident_date": str(date.today() + timedelta(days=2))}, "future"),
    ({"line_items": []}, "at least 1"),
    ({"description": "short"}, "at least 10"),
])
def test_submit_validation(change, msg):
    r = client.post("/api/claims", json=claim_body(**change))
    assert r.status_code == 422 and msg in r.text


def test_process_twice_conflicts_then_review_flow():
    cid = sql("SELECT claim_id FROM eval_labels WHERE scenario='no_collision_coverage' ORDER BY claim_id "
              "OFFSET 2 LIMIT 1")[0]
    audit.supersede_open_runs(cid)            # independent of earlier runs on this database
    assert client.post(f"/api/claims/{cid}/process").status_code == 202
    assert client.post(f"/api/claims/{cid}/process").status_code == 409          # already queued
    assert Worker("w").run_once()["outcome"] == "awaiting_approval"
    assert client.post(f"/api/claims/{cid}/process").status_code == 409          # waiting for adjuster
    assert any(r["claim_id"] == cid for r in client.get("/api/reviews").json())

    bad = client.post(f"/api/reviews/{cid}", json={"action": "override", "reviewer": "a", "decision": "approve"})
    assert bad.status_code == 422
    ok = client.post(f"/api/reviews/{cid}", json={"action": "approve", "reviewer": "adj-api"})
    assert ok.status_code == 200 and ok.json()["status"] == "denied" and "Dear" in ok.json()["letter"]["body"]
    assert client.post(f"/api/reviews/{cid}", json={"action": "approve", "reviewer": "x"}).status_code == 409
    m = client.get("/api/metrics").json()
    assert m["decisions"]["total"] >= 1 and "avg_review_minutes" in m["reviews"]


def test_unknown_claim_404():
    assert client.get("/api/claims/CLM-000000").status_code == 404


def test_api_key_auth(monkeypatch):
    monkeypatch.setattr(settings, "api_keys", "k1,k2")
    assert client.get("/api/metrics").status_code == 401
    assert client.get("/api/metrics", headers={"X-API-Key": "nope"}).status_code == 401
    assert client.get("/api/metrics", headers={"X-API-Key": "k2"}).status_code == 200
    assert client.get("/health").status_code == 200                                # health stays open


def test_dashboard_served():
    r = client.get("/")
    assert r.status_code == 200 and "ClaimPilot" in r.text
    assert "esc(" in client.get("/static/app.js").text                         # customer text is escaped


# ---------------------------------------------------------------- queue behaviour

def test_two_workers_never_take_the_same_job():
    cid = sql("SELECT claim_id FROM eval_labels ORDER BY claim_id OFFSET 40 LIMIT 1")[0]
    jobs.enqueue(cid)
    got, barrier = [], threading.Barrier(4)

    def grab(i):
        barrier.wait()
        got.append(jobs.take_next(f"w{i}"))
    threads = [threading.Thread(target=grab, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len([j for j in got if j]) == 1


def test_failed_job_retries_with_backoff_then_gives_up(monkeypatch):
    monkeypatch.setattr(settings, "job_max_attempts", 2)
    monkeypatch.setattr(worker_mod, "run_claim", lambda cid: (_ for _ in ()).throw(TimeoutError("LLM down")))
    cid = sql("SELECT claim_id FROM eval_labels ORDER BY claim_id OFFSET 41 LIMIT 1")[0]
    job_id = jobs.enqueue(cid)
    assert Worker("w").run_once()["outcome"] == "queued"                          # attempt 1: retry later
    status, attempts, later = sql("SELECT status, attempts, available_at > now() FROM claim_jobs WHERE job_id=%s",
                                  job_id)
    assert (status, attempts, later) == ("queued", 1, True)
    assert Worker("w").run_once() is None                                         # backoff not over yet
    sql("UPDATE claim_jobs SET available_at = now() WHERE job_id=%s", job_id)
    assert Worker("w").run_once()["outcome"] == "failed"                          # attempt 2: give up
    assert "LLM down" in sql("SELECT error FROM claim_jobs WHERE job_id=%s", job_id)[0]


def test_stuck_job_is_requeued():
    cid = sql("SELECT claim_id FROM eval_labels ORDER BY claim_id OFFSET 42 LIMIT 1")[0]
    job_id = jobs.enqueue(cid)
    jobs.take_next("dead-worker")
    sql("UPDATE claim_jobs SET started_at = now() - interval '1 hour' WHERE job_id=%s", job_id)
    assert jobs.requeue_stuck() >= 1
    assert sql("SELECT status FROM claim_jobs WHERE job_id=%s", job_id)[0] == "queued"



# ---------------------------------------------------------------- public demo deployment

def test_demo_mode_public_access_with_daily_cap(monkeypatch):
    monkeypatch.setattr(settings, "api_keys", "admin")
    monkeypatch.setattr(settings, "demo_mode", True)
    used = sql("SELECT count(*) FROM claim_jobs WHERE created_at >= date_trunc('day', now())")[0]
    monkeypatch.setattr(settings, "demo_daily_claim_limit", used + 1)
    ids = [r[0] for r in psycopg.connect(settings.database_url).execute(
        "SELECT claim_id FROM eval_labels ORDER BY claim_id OFFSET 60 LIMIT 3").fetchall()]
    for cid in ids:
        audit.supersede_open_runs(cid)

    assert client.get("/api/metrics").status_code == 200                       # browse without a key
    assert client.post(f"/api/claims/{ids[0]}/process").status_code == 202     # within the cap
    r = client.post(f"/api/claims/{ids[1]}/process")
    assert r.status_code == 429 and "Daily demo limit" in r.text               # cap protects the LLM quota
    assert client.post(f"/api/claims/{ids[1]}/process", headers={"X-API-Key": "admin"}).status_code == 202
    assert client.post("/api/claims", json=claim_body()).status_code == 401   # new submissions: admin only
    assert client.get("/api/info").json()["demo_mode"] is True


def test_demo_per_visitor_limit(monkeypatch):
    from claimpilot.api import app as app_mod
    monkeypatch.setattr(settings, "api_keys", "admin")
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "demo_daily_claim_limit", 10_000)
    monkeypatch.setattr(settings, "demo_per_client_limit", 1)
    monkeypatch.setattr(app_mod, "_client_counts", {})
    ids = [r[0] for r in psycopg.connect(settings.database_url).execute(
        "SELECT claim_id FROM eval_labels ORDER BY claim_id OFFSET 70 LIMIT 2").fetchall()]
    for cid in ids:
        audit.supersede_open_runs(cid)
    assert client.post(f"/api/claims/{ids[0]}/process").status_code == 202
    r = client.post(f"/api/claims/{ids[1]}/process")
    assert r.status_code == 429 and "per visitor" in r.text


def test_embedded_worker_processes_queue(monkeypatch):
    import time as _time
    monkeypatch.setattr(settings, "embedded_worker", True)
    monkeypatch.setattr(settings, "worker_poll_seconds", 0.2)
    cid = sql("SELECT claim_id FROM eval_labels WHERE scenario='covered_collision_small' ORDER BY claim_id "
              "OFFSET 5 LIMIT 1")[0]
    audit.supersede_open_runs(cid)
    with TestClient(app) as c:                                                 # runs the app lifespan
        job_id = c.post(f"/api/claims/{cid}/process").json()["job_id"]
        for _ in range(50):
            if sql("SELECT status FROM claim_jobs WHERE job_id=%s", job_id)[0] == "done":
                break
            _time.sleep(0.2)
    assert sql("SELECT status, worker_id FROM claim_jobs WHERE job_id=%s", job_id)[0] == "done"
    assert sql("SELECT worker_id FROM claim_jobs WHERE job_id=%s", job_id)[0].startswith("embedded:")
