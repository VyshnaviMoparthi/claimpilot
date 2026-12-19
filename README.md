# ClaimPilot

[![CI](https://github.com/VyshnaviMoparthi/claimpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/VyshnaviMoparthi/claimpilot/actions/workflows/ci.yml)

A multi-agent system that processes auto insurance claims, with a human adjuster in the loop. LLM agents read the
claim, check the policy and look for fraud; a rules engine in code decides the outcome and the payout; anything
risky pauses until an adjuster approves it. Built with LangGraph, FastAPI and Postgres. All data is synthetic.

![Adjuster workflow: process a claim, read each agent's findings, decide, and see the customer letter](docs/demo.gif)

<sub>UI walkthrough recorded with the offline test model. With Gemini the flow is the same; the agents' text differs.</sub>

## Why I built this

I've worked on supply chain and finance projects, and for this one I wanted to try a domain I didn't know. Insurance
claims have strict rules about money, so it was a good test: can agents make these decisions safely? I expected the
agents to be the hard part, but most of the time went into deciding what the LLM should not do. The moment that stuck
with me: a customer wrote "slick tires I run on weekends at the circuit", the model read it as normal driving, and the
claim would have been paid with no human looking. That one case changed how I designed the approval path.

## Results

Hard eval set: 37 claim descriptions written to be difficult: use implied without keywords ("a paying passenger the
app matched me with"), misleading keywords ("I *used to* drive for Uber"), typos, and parked-car losses. In 20 of the
37, the hidden vehicle use changes the coverage decision. Model: `gemini-3.5-flash-lite` (free tier), 19 Dec 2026.

| | Keyword baseline | Gemini |
|---|---|---|
| Vehicle use read correctly (intake agent only) | 2/37 | 36/37 |
| Correct decision and payout (full pipeline) | 4/37 | 36/37 |
| Unsafe auto-decisions: wrong, and no human saw it | 20 | 1 |

The one unsafe decision: "slick tires I run on weekends at the circuit" was read as personal use (it means track
use, which is excluded) and the claim was paid automatically. The fix is a second LLM check that runs only before
automatic approvals (`verify_approval`). On a targeted re-run of 13 claims (that claim plus the 12 with misleading
keywords) it caught the claim and there were 0 unsafe decisions. **The full 37-claim re-run with the fix is still to
do**, so the full-set number above is the pre-fix one. Report: [evals/REPORT.md](evals/REPORT.md).

The same set scored 37/37 on intake one day and 36/37 the next, at temperature 0. One run is not proof.

## How it works

```mermaid
flowchart LR
    A[Claim submitted] --> B[Intake agent<br/>reads the customer's words]
    B --> C{Supervisor}
    C -->|parallel| D[Coverage agent<br/>policy search + citations]
    C -->|parallel| E[Fraud agent<br/>signals + history]
    D & E --> F[Estimate agent<br/>checks the repair bill]
    F --> G[Rules engine<br/>decision + payout in code]
    G -->|needs review| H[Human adjuster<br/>approve / override]
    G -->|auto-approve| V[Second check]
    V -->|any doubt| H
    V -->|clear| L[Letter agent]
    H --> L --> Z[Final decision + audit trail]
```

- **The LLM never computes money.** Agents extract facts (how the car was used, fraud signals, estimate problems)
  and explain them. `domain/rules.py` makes the decision and computes the payout.
- **The supervisor is mostly rules.** The LLM proposes the first plan (which specialists to run, in parallel or
  not); code validates it, and every later step is determined by what has finished. An earlier version asked the
  LLM every round, and those calls added nothing (cutting them took calls per claim from 12.2 to 8.9).
- **Fail closed.** A crashed agent, a failed second check, or an agent disagreeing with the rules sends the claim to
  a human. Every denial is reviewed. The fraud agent can raise a flag but not clear one. Citations the coverage agent
  didn't actually retrieve are removed.
- **Durable pauses.** LangGraph `interrupt()` with a Postgres checkpointer, so a claim waiting for an adjuster
  survives restarts. Overrides are validated and capped at the policy maximum.
- **Everything is recorded.** Each agent step, tool call, token count and adjuster decision goes to Postgres.

More: [architecture](docs/architecture.md) · [evaluation](docs/evaluation.md) · [API, worker, deployment](docs/operations.md)

## Limitations

- **The evals are self-made.** The 300 standard claims come from 20 scenario templates, and their labels come from
  the same rules engine the system uses, so high scores there show consistency, not real-world accuracy. The 37 hard
  cases were hand-written for this project. There is no real claims data.
- **Small numbers.** n=37 is enough to find failures, not to estimate an accuracy rate.
- **Confidence isn't calibrated.** The intake agent's one wrong answer came with 0.90 confidence, the same as its
  right ones, so the low-confidence guardrail did not catch it.
- **Prompt injection** is tested on a small adversarial set (see [evaluation](docs/evaluation.md)); a determined
  attacker would get further than these cases.
- **Defaults on a fresh clone:** policy search uses an offline hashing embedder (keyword-like, not semantic) unless
  `EMBEDDING_PROVIDER` is set; the fraud score is rules only, because the ML model needs the Kaggle dataset
  downloaded and trained separately; LLM cost is only tracked for models with prices in `llm.py` (not Gemini).
- **Not production.** Adjusters are identified by a typed name, not a login; there are no schema migrations
  (`schema.sql` only); the dashboard is a single static page; the free deployment sleeps when idle.

## Run it

```bash
cp .env.example .env            # add GEMINI_API_KEY, or set LLM_PROVIDER=scripted to run offline
docker compose up --build       # Postgres, data setup, API, worker
open http://localhost:8000      # dashboard; API docs at /docs
```

In the dashboard, process `CLM-000006` (a staged theft), read what each agent found, then approve or override.

Tests: `pytest` (70 tests; 21 run without Postgres). Evals: `python scripts/eval_graph.py --set hard`.

*ClaimPilot Mutual is a fictional insurer, and the policy wording is not a real insurance contract.*
