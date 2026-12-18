"""ClaimPilot HTTP API + adjuster dashboard.

Run:  uvicorn claimpilot.api.app:app --reload        (worker:  python -m claimpilot.worker)
Docs: http://localhost:8000/docs
"""
from __future__ import annotations

import hmac
import logging
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError

from .. import audit, jobs
from .. import repository as repo
from ..agents.schemas import ReviewInput
from ..config import settings
from ..db import connection
from ..graph import GRAPH_VERSION
from ..llm import model_name
from ..runner import ClaimBusy, resume_claim
from .schemas import ClaimCreated, ClaimIn

log = logging.getLogger("claimpilot.api")
STATIC = Path(__file__).parent / "static"

app = FastAPI(title="ClaimPilot", version=GRAPH_VERSION,
              description="Multi-agent auto insurance claims processing with human-in-the-loop review.")


# ---------------------------------------------------------------- cross-cutting

def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    keys = [k.strip() for k in settings.api_keys.split(",") if k.strip()]
    if not keys:
        return  # auth disabled (local dev)
    if not x_api_key or not any(hmac.compare_digest(x_api_key, k) for k in keys):
        raise HTTPException(401, "missing or invalid X-API-Key")


@app.middleware("http")
async def request_context(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["x-request-id"] = rid
    log.info("%s %s %s %dms rid=%s", request.method, request.url.path, response.status_code,
             (time.perf_counter() - start) * 1000, rid)
    return response


@app.exception_handler(repo.NotFound)
async def not_found(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=404)


@app.exception_handler(ClaimBusy)
@app.exception_handler(jobs.JobExists)
async def conflict(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=409)


api = Depends(require_api_key)


# ---------------------------------------------------------------- endpoints

@app.get("/health", tags=["ops"])
def health():
    with connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok", "graph_version": GRAPH_VERSION, "model": model_name(),
            "auth": "on" if settings.api_keys else "off"}


@app.post("/api/claims", status_code=201, response_model=ClaimCreated, tags=["claims"], dependencies=[api])
def submit_claim(body: ClaimIn, response: Response, idempotency_key: str | None = Header(default=None)):
    """Submit a new claim (FNOL). It is queued for the agents right away.
    Send an `Idempotency-Key` header so a retried request never creates a second claim."""
    if not repo.policy_exists(body.policy_number):
        raise HTTPException(422, f"policy {body.policy_number} not found")
    claim_id, created = repo.create_claim(body.model_dump(mode="json"), idempotency_key)
    if not created:                                    # replayed request: nothing new was created
        response.status_code = 200
        job = jobs.latest_job(claim_id)
        return ClaimCreated(claim_id=claim_id, job_id=job and job["job_id"], status="duplicate",
                            duplicate_submission=True)
    return ClaimCreated(claim_id=claim_id, job_id=jobs.enqueue(claim_id), status="queued")


@app.post("/api/claims/{claim_id}/process", status_code=202, tags=["claims"], dependencies=[api])
def process_claim(claim_id: str):
    """Queue an existing claim for the agents (e.g. one of the seeded demo claims)."""
    repo.get_claim(claim_id)
    run = audit.latest_run(claim_id)
    if run and run["status"] == "interrupted":
        raise ClaimBusy(f"{claim_id} is waiting for an adjuster; review it instead")
    return {"claim_id": claim_id, "job_id": jobs.enqueue(claim_id), "status": "queued"}


@app.get("/api/claims", tags=["claims"], dependencies=[api])
def list_claims(status: str | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    return repo.list_claims(status, limit, offset)


@app.get("/api/claims/{claim_id}", tags=["claims"], dependencies=[api])
def get_claim(claim_id: str):
    """The claim, every agent step and its reasoning, the review request and the final decision + letter."""
    return repo.claim_view(claim_id)


@app.get("/api/reviews", tags=["reviews"], dependencies=[api])
def review_queue():
    return audit.pending_approvals()


@app.post("/api/reviews/{claim_id}", tags=["reviews"], dependencies=[api])
def submit_review(claim_id: str, body: dict):
    """Adjuster decision: `{"action": "approve", "reviewer": "..."}` or
    `{"action": "override", "reviewer": "...", "decision": "approve", "payout": 1500, "notes": "..."}`."""
    try:
        review = ReviewInput.model_validate(body)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False)) from e
    try:
        state = resume_claim(claim_id, review)
    except ValueError as e:                       # e.g. payout above the policy maximum
        raise HTTPException(422, str(e)) from e
    return {"claim_id": claim_id, "status": state.get("status"), "final": state.get("final"),
            "letter": state.get("letter")}


@app.get("/api/metrics", tags=["ops"], dependencies=[api])
def metrics():
    return repo.metrics()


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(STATIC / "index.html")
