"""The LangGraph workflow.

    START -> intake -> supervisor --(Send, parallel)--> coverage / fraud / estimate -> supervisor
                           |
                           +--> decide --(needs review)----------------> human_review [interrupt] --+
                                   |                                    ^ (flagged)                     v
                                   +--(auto-approve)--> verify_approval-+--(clear)------------> letter -> finalize -> END
"""
from __future__ import annotations

import operator
from typing import Annotated, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from .agents import nodes

GRAPH_VERSION = "0.7.0"


class ClaimState(TypedDict, total=False):
    claim_id: str
    run_id: str
    claim: dict
    policy: dict
    vehicle: dict
    intake: dict
    coverage: dict
    fraud: dict
    estimate: dict
    decision: dict
    final: dict                  # decision after human review (or the recommendation, if straight-through)
    letter: dict
    status: str
    next_workers: list[str]
    supervisor_rounds: int
    completed: Annotated[list[str], operator.add]     # parallel workers append safely
    errors: Annotated[list[dict], operator.add]
    plan_history: Annotated[list[dict], operator.add]


def build_graph(checkpointer=None):
    g = StateGraph(ClaimState)
    g.add_node("intake", nodes.intake)
    g.add_node("supervisor", nodes.supervisor)
    g.add_node("coverage", nodes.coverage)
    g.add_node("fraud", nodes.fraud)
    g.add_node("estimate", nodes.estimate)
    g.add_node("decide", nodes.decide)
    g.add_node("verify_approval", nodes.verify_approval)
    g.add_node("human_review", nodes.human_review)
    g.add_node("letter", nodes.letter)
    g.add_node("finalize", nodes.finalize)

    g.add_edge(START, "intake")
    g.add_edge("intake", "supervisor")
    g.add_conditional_edges("supervisor", nodes.route, ["coverage", "fraud", "estimate", "decide"])
    for w in nodes.WORKERS:
        g.add_edge(w, "supervisor")
    g.add_conditional_edges("decide", nodes.route_after_decide, ["human_review", "verify_approval"])
    g.add_conditional_edges("verify_approval", nodes.route_after_verify, ["human_review", "letter"])
    g.add_edge("human_review", "letter")
    g.add_edge("letter", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())
