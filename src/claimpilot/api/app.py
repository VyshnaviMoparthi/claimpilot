"""ClaimPilot HTTP API + adjuster dashboard.

Run:  uvicorn claimpilot.api.app:app --reload        (worker:  python -m claimpilot.worker)
Docs: http://localhost:8000/docs
"""
from __future__ import annotations

import hmac
import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from .. import audit, jobs
from .. import repository as repo
from ..agents.schemas import ReviewInput
from ..config import settings
from ..db import connection, one
from ..graph import GRAPH_VERSION
from ..llm import model_name
from ..runner import ClaimBusy, resume_claim
from .schemas import ClaimCreated, ClaimIn

log = logging.getLogger("claimpilot.api")
STATIC = Path(__file__).parent / "static"

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """With EMBEDDED_WORKER=true the claim worker runs as a thread in this process, so the whole system fits in
    one free web service. Locally and in Docker Compose the worker is its own process instead."""
    worker = None
    if settings.embedded_worker:
        from ..worker import Worker
        worker = Worker(worker_id=f"embedded:{uuid.uuid4().hex[:6]}")
        threading.Thread(target=worker.run_forever, kwargs={"install_signals": False},
                         name="claim-worker", daemon=True).start()
        log.info("embedded worker started")
    yield
    if worker:
        worker.stop()


app = FastAPI(title="ClaimPilot", version=GRAPH_VERSION, lifespan=lifespan,
              description="Multi-agent auto insurance claims processing with human-in-the-loop review.")


# ---------------------------------------------------------------- cross-cutting

def _keys() -> list[str]:
    return [k.strip() for k in settings.api_keys.split(",") if k.strip()]


def has_valid_key(x_api_key: str | None) -> bool:
    return x_api_key is not None and any(hmac.compare_digest(x_api_key, k) for k in _keys())


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Admin endpoints (e.g. submitting new claims). Fails closed: with no API_KEYS configured, every request is
    refused unless AUTH_DISABLED=true was set on purpose (local development only)."""
    if not _keys():
        if settings.auth_disabled:
            return
        raise HTTPException(401, "API_KEYS is not configured on this server")
    if not has_valid_key(x_api_key):
        raise HTTPException(401, "missing or invalid X-API-Key")


def public_in_demo(x_api_key: str | None = Header(default=None)) -> None:
    """In DEMO_MODE anyone can browse, process demo claims and act as adjuster; otherwise a key is required."""
    if not settings.demo_mode:
        require_api_key(x_api_key)


_client_counts: dict[tuple[str, str], int] = {}
_client_lock = threading.Lock()


def check_demo_budget(x_api_key: str | None, client_ip: str) -> None:
    """Protect the LLM quota on a public link: a daily cap for everyone, and a smaller one per visitor so one
    person can't use it all. The per-visitor count is in memory (one instance; resets on restart)."""
    if not settings.demo_mode or has_valid_key(x_api_key):
        return
    day = time.strftime("%Y-%m-%d", time.gmtime())
    with _client_lock:
        n = _client_counts.get((day, client_ip), 0)
        if n >= settings.demo_per_client_limit:
            raise HTTPException(429, f"You've processed {n} claims today, the demo limit per visitor. "
                                     "Browse the processed claims, or try again tomorrow.")
        for key in [k for k in _client_counts if k[0] != day]:
            del _client_counts[key]
    with connection() as conn:
        used = one(conn.execute("SELECT count(*) n FROM claim_jobs WHERE created_at >= date_trunc('day', now())"
                                ).fetchone())["n"]
    if used >= settings.demo_daily_claim_limit:
        raise HTTPException(429, f"Daily demo limit reached ({settings.demo_daily_claim_limit} claims). "
                                 "Browse the processed claims, or try again tomorrow.")
    with _client_lock:
        _client_counts[(day, client_ip)] = _client_counts.get((day, client_ip), 0) + 1


@app.middleware("http")
async def request_context(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["x-request-id"] = rid
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        # The dashboard loads only its own files; inline scripts are refused (XSS backstop behind esc()).
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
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
demo = Depends(public_in_demo)


# ---------------------------------------------------------------- endpoints

@app.get("/health", tags=["ops"])
def health():
    """Liveness for the host's health checks. Says nothing about configuration."""
    with connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/api/info", tags=["ops"], dependencies=[demo])
def info():
    """What the dashboard needs to know about this deployment."""
    return {"graph_version": GRAPH_VERSION, "model": model_name(), "auth": "on" if _keys() else "off",
            "demo_mode": settings.demo_mode,
            "demo_daily_claim_limit": settings.demo_daily_claim_limit if settings.demo_mode else None,
            "demo_per_client_limit": settings.demo_per_client_limit if settings.demo_mode else None}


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
        return ClaimCreated(claim_id=claim_id, job_id=job["job_id"] if job else None, status="duplicate",
                            duplicate_submission=True)
    return ClaimCreated(claim_id=claim_id, job_id=jobs.enqueue(claim_id), status="queued")


@app.post("/api/claims/{claim_id}/process", status_code=202, tags=["claims"], dependencies=[demo])
def process_claim(claim_id: str, request: Request, x_api_key: str | None = Header(default=None)):
    """Queue an existing claim for the agents (e.g. one of the seeded demo claims)."""
    repo.get_claim(claim_id)
    check_demo_budget(x_api_key, request.client.host if request.client else "unknown")
    run = audit.latest_run(claim_id)
    if run and run["status"] == "interrupted":
        raise ClaimBusy(f"{claim_id} is waiting for an adjuster; review it instead")
    return {"claim_id": claim_id, "job_id": jobs.enqueue(claim_id), "status": "queued"}


@app.get("/api/claims", tags=["claims"], dependencies=[demo])
def list_claims(status: str | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    return repo.list_claims(status, limit, offset)


@app.get("/api/claims/{claim_id}", tags=["claims"], dependencies=[demo])
def get_claim(claim_id: str):
    """The claim, every agent step and its reasoning, the review request and the final decision + letter."""
    return repo.claim_view(claim_id)


@app.get("/api/reviews", tags=["reviews"], dependencies=[demo])
def review_queue():
    return audit.pending_approvals()


@app.post("/api/reviews/{claim_id}", tags=["reviews"], dependencies=[demo])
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


@app.get("/api/metrics", tags=["ops"], dependencies=[demo])
def metrics():
    return repo.metrics()


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
