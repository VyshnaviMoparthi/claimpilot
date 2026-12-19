"""Run claims through the graph, pause for human review, and resume after the adjuster decides."""
from __future__ import annotations

import logging

from . import audit
from . import repository as repo
from .agents.nodes import max_payout
from .agents.schemas import ReviewInput
from .checkpoint import get_checkpointer
from .graph import GRAPH_VERSION, build_graph

log = logging.getLogger("claimpilot.runner")
_graph = None


class ClaimBusy(RuntimeError):
    """The claim is already waiting for an adjuster, or another resume is in progress."""


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph(get_checkpointer())
    return _graph


def _config(thread_id: str, claim_id: str, run_id: str, phase: str) -> dict:
    """Tags + metadata show up on the LangSmith trace, so a trace can be found from a claim id or run id
    (and the audit tables can be joined to traces)."""
    from .llm import model_name
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": 40,
            "run_name": f"claim {claim_id} ({phase})",
            "tags": ["claimpilot", phase, model_name()],
            "metadata": {"claim_id": claim_id, "run_id": run_id, "graph_version": GRAPH_VERSION,
                         "model": model_name()}}


def _finish(run_id: str, claim_id: str, state: dict) -> dict:
    if "__interrupt__" in state:
        audit.finish_run(run_id, "interrupted")
        return state | {"run_id": run_id, "status": "awaiting_approval",
                        "review_request": state["__interrupt__"][0].value}
    audit.finish_run(run_id, "completed")
    return state | {"run_id": run_id}


def run_claim(claim_id: str, graph=None, allow_rerun: bool = False) -> dict:
    """Process a claim. Returns with status 'awaiting_approval' if a human must decide."""
    prev = audit.latest_run(claim_id)
    if prev and prev["status"] in ("interrupted", "running") and not allow_rerun:
        raise ClaimBusy(f"{claim_id} already has a run in status '{prev['status']}'")
    if prev and prev["status"] == "interrupted":
        audit.supersede_open_runs(claim_id)
    graph = graph or get_graph()
    run_id, thread_id = audit.create_run(claim_id, GRAPH_VERSION)
    try:
        state = graph.invoke({"claim_id": claim_id, "run_id": run_id},
                             config=_config(thread_id, claim_id, run_id, "process"))
    except Exception as e:
        log.exception("run %s failed", run_id)
        audit.finish_run(run_id, "failed", f"{type(e).__name__}: {e}")
        audit.set_claim_status(claim_id, "error")
        raise
    return _finish(run_id, claim_id, state)


def validate_review(claim_id: str, review: ReviewInput) -> None:
    """Reject bad input before touching the graph (the node checks again: defense in depth)."""
    if review.action == "override" and review.decision == "approve":
        claim = repo.get_claim(claim_id)
        policy = repo.get_policy(claim.policy_number)
        vehicle = repo.get_vehicle(policy.vin)
        cap = max_payout(policy.model_dump(mode="json"), vehicle.model_dump(mode="json"))
        if review.payout is None or review.payout > float(cap):
            raise ValueError(f"payout ${review.payout:,.2f} is above the policy maximum ${cap:,.2f}")


def resume_claim(claim_id: str, review: ReviewInput | dict, graph=None) -> dict:
    """Continue a paused claim with the adjuster's decision. Works from any process, after restarts."""
    from langgraph.types import Command

    review = review if isinstance(review, ReviewInput) else ReviewInput.model_validate(review)
    run = audit.latest_run(claim_id)
    if not run or run["status"] != "interrupted":
        raise ClaimBusy(f"{claim_id} is not waiting for review")
    validate_review(claim_id, review)
    if not audit.claim_run(str(run["run_id"])):          # atomic: two adjusters can't both resume
        raise ClaimBusy(f"{claim_id} is already being resumed")
    graph = graph or get_graph()
    try:
        state = graph.invoke(Command(resume=review.model_dump(mode="json")),
                             config=_config(run["thread_id"], claim_id, str(run["run_id"]), "resume"))
    except Exception as e:
        log.exception("resume of %s failed", claim_id)
        audit.finish_run(str(run["run_id"]), "interrupted", f"resume failed: {type(e).__name__}: {e}")
        raise
    return _finish(str(run["run_id"]), claim_id, state)
