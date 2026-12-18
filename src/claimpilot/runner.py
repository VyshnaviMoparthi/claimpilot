"""Run one claim through the graph with a tracked workflow run."""
from __future__ import annotations

import logging

from . import audit
from .graph import GRAPH_VERSION, build_graph

log = logging.getLogger("claimpilot.runner")
_graph = None


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


def run_claim(claim_id: str, graph=None) -> dict:
    graph = graph or get_graph()
    run_id, thread_id = audit.create_run(claim_id, GRAPH_VERSION)
    try:
        state = graph.invoke({"claim_id": claim_id, "run_id": run_id},
                             config={"configurable": {"thread_id": thread_id}, "recursion_limit": 30})
    except Exception as e:
        log.exception("run %s failed", run_id)
        audit.finish_run(run_id, "failed", f"{type(e).__name__}: {e}")
        audit.set_claim_status(claim_id, "error")
        raise
    audit.finish_run(run_id, "completed")
    return state | {"run_id": run_id}
