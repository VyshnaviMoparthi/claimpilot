# ClaimPilot

[![CI](https://github.com/VyshnaviMoparthi/claimpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/VyshnaviMoparthi/claimpilot/actions/workflows/ci.yml)

**A production-style multi-agent system that processes auto insurance claims, with a human adjuster in the loop.**
A LangGraph supervisor sends each claim to specialist agents (coverage, fraud, estimate). Payouts and policy limits
are computed in code, risky decisions pause for a human, and every step is auditable.

**Live demo:** _link coming soon_ · **Stack:** Python · LangGraph · Gemini (any LLM) · FastAPI · Postgres + pgvector · Docker

![Adjuster workflow: process a claim, read each agent's findings, decide, and see the customer letter](docs/demo.gif)

<sub>UI walkthrough recorded with the offline test model; the live demo runs the same flow with Gemini.</sub>

## Results

Evaluated on a hard set of 37 claims written the way customers really write: implied facts ("a paying passenger
the app matched me with"), misleading keywords ("I *used to* drive for Uber"), typos and slang.

| | Keyword baseline | ClaimPilot (Gemini 3.5 Flash-Lite) |
|---|---|---|
| Reads the hidden vehicle use correctly | 5% | **97%** |
| Correct final decision and payout | 11% | **97%** |
| **Unsafe auto-decisions** (wrong, and no human saw it) | 20 | 1 → **0** after the fix below |
| LLM calls per claim | n/a | 12.2 → **8.9** (−27%) |

The one unsafe decision the evals found ("slick tires I run on weekends at the circuit" read as personal use) led
to a targeted fix: a second check on the only path with no human, costing one extra call on automatic approvals
only. A targeted re-run confirmed it. Details: [docs/evaluation.md](docs/evaluation.md).

## How it works

```mermaid
flowchart LR
    A[Claim submitted] --> B[Intake agent<br/>reads the customer's words]
    B --> C{Supervisor}
    C -->|parallel| D[Coverage agent<br/>policy RAG + citations]
    C -->|parallel| E[Fraud agent<br/>signals + history]
    D & E --> F[Estimate agent<br/>validates repair bill]
    F --> G[Rules engine<br/>decision + payout in code]
    G -->|risky| H[Human adjuster<br/>approve / override]
    G -->|auto-approve| V[Second check]
    V -->|any doubt| H
    V -->|clear| L[Letter agent]
    H --> L --> Z[Final decision + audit trail]
```

## Engineering highlights

- **LLMs judge, code decides money.** Agents extract facts and explain; a deterministic rules engine computes every
  payout, so results are exact, repeatable and auditable.
- **Guardrails with tests:** citations are checked against what retrieval actually returned; agents that disagree
  with the rules go to a human; the fraud agent can raise a flag but never clear one; a crashed agent fails closed.
- **Durable human-in-the-loop:** LangGraph `interrupt()` + Postgres checkpointer. A claim can wait days for an
  adjuster and survive restarts; overrides are validated and capped at the policy maximum.
- **Eval-driven:** component and end-to-end evals against a keyword baseline, an *unsafe auto-decisions* metric,
  and a CI gate that fails the build if it's ever above zero.
- **Cost-aware:** LLM calls measured per run and cut 27%; a shared rate limiter keeps parallel agents under quota.
- **Production plumbing:** FastAPI, Postgres job queue (`SKIP LOCKED`, retries, stuck-job recovery), idempotent
  submissions, API keys, audit tables for every step and tool call, LangSmith tracing, Docker, and CI that runs the
  full stack.
- **Privacy:** agents never see the customer's name, email or date of birth; the name is added to the letter after
  the LLM writes it.
- **Model-agnostic:** Gemini, OpenAI, Anthropic or a local Ollama model with one line in `.env`; an offline scripted
  model runs the whole graph in tests and CI for free.

## Run it

```bash
cp .env.example .env            # add a free GEMINI_API_KEY, or set LLM_PROVIDER=scripted to run offline
docker compose up --build       # Postgres + data setup + API + worker
open http://localhost:8000      # adjuster dashboard (API docs at /docs)
```

Type `CLM-000006` in the dashboard and click **Process**: the agents' findings appear, then approve or override
and read the letter sent to the customer. Free deployment (Render + Neon): [docs/operations.md](docs/operations.md).

## More

- [Architecture and design](docs/architecture.md): agents, guardrails, human-in-the-loop, tools, data model
- [Evaluation](docs/evaluation.md): hard set, results, what the evals changed, tracing
- [Running, API and deployment](docs/operations.md): endpoints, worker queue, Docker, free hosting
- [Agent graph](docs/graph.md): generated from the LangGraph code
- [Latest eval report](evals/REPORT.md)

*ClaimPilot Mutual is a fictional insurer. All data is synthetic; policy wording is not a real insurance contract.*
