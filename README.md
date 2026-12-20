# ClaimPilot

[![CI](https://github.com/VyshnaviMoparthi/claimpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/VyshnaviMoparthi/claimpilot/actions/workflows/ci.yml)

ClaimPilot processes auto insurance claims with a team of LLM agents and a human adjuster. The agents read the
claim, check the policy and look for fraud. They don't decide anything about money, though: a rules engine in plain
Python does that, and anything risky waits for an adjuster. It's built on LangGraph, FastAPI and Postgres, and all
the data is made up.

![Adjuster workflow: process a claim, read each agent's findings, decide, and see the customer letter](docs/demo.gif)

<sub>This walkthrough was recorded with the offline test model. With Gemini it's the same flow; only the agents' wording changes.</sub>

## Why I built this

I've worked on supply chain and finance projects, and for this one I wanted to try a domain I didn't know. Insurance
claims have strict rules about money, so it was a good test: can agents make these decisions safely? I expected the
agents to be the hard part, but most of the time went into deciding what the LLM should not do. The moment that stuck
with me: a customer wrote "slick tires I run on weekends at the circuit", the model read it as normal driving, and the
claim would have been paid with no human looking. That one case changed how I designed the approval path.

## Results

I tested it on 37 hard claims. These are written the way people actually write: they hint at how the car was used
without saying it ("a paying passenger the app matched me with"), they mention Uber when it doesn't matter ("I *used
to* drive for Uber"), and some are full of typos. In 20 of them, the hidden detail flips the decision. Model:
`gemini-3.5-flash-lite` on the free tier, 20 Dec 2026.

| | Keyword baseline | Gemini |
|---|---|---|
| Vehicle use read correctly (intake agent only) | 2/37 | 36/37 |
| Correct decision and payout (full pipeline) | 4/37 | 37/37 |
| Unsafe auto-decisions: wrong, and no human saw it | 20 | 0 |

The day before, the same run scored 36/37 with 1 unsafe decision: the slick-tires claim. The model called it personal
use, but it's track use, which the policy excludes, and the claim got paid without anyone checking. So now there's a
second LLM check right before any automatic approval (`verify_approval`). In a 13-claim re-test it caught that claim.
In the latest full run the pipeline read the claim correctly the first time, so the check is there for the days it
doesn't.
Full report: [evals/REPORT.md](evals/REPORT.md).

One more thing I didn't expect: the same claims scored 37/37 on intake one day and 36/37 the next.
A single good run doesn't prove much.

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

The LLM never does the math on money. Agents pull out facts (how the car was used, fraud signals, problems with the
repair estimate) and explain them, and `domain/rules.py` decides and calculates the payout.

The supervisor is mostly rules too. The LLM picks the first plan, like which specialists to run in parallel. After
that, code knows what's left to do. My first version asked the LLM every round, and those calls didn't change
anything, so I cut them. That took LLM calls per claim from 12.2 to 8.9.

When something goes wrong, the claim goes to a person. That covers a crashed agent, a failed second check, and an
agent that disagrees with the rules. Every denial gets reviewed. The fraud agent can raise a flag but can't clear
one, and if the coverage agent cites policy text it never actually retrieved, that citation is dropped.

A claim waiting for an adjuster can sit there for days. It survives restarts because LangGraph saves the state in
Postgres (`interrupt()` plus a checkpointer). Adjuster overrides are checked and can't go above the policy maximum.
Every agent step, tool call, token count and adjuster decision is saved, so you can always see why a claim ended up
where it did.

More detail: [architecture](docs/architecture.md), [evaluation](docs/evaluation.md),
[API, worker and deployment](docs/operations.md).

## Limitations

- The evals are self-made. The 300 standard claims come from 20 templates, and their right answers come from the
  same rules engine the system uses. So scoring well on them shows the parts agree with each other, not that it
  works on real claims. The 37 hard cases were written for this project too. There's no real claims data here.
- 37 is enough to find mistakes, not to tell you an accuracy rate.
- The confidence scores don't mean much. The intake agent's one wrong answer came with 0.90 confidence, same as the
  right ones, so the low-confidence check never fired.
- Prompt injection is only tested on 8 cases (see [evaluation](docs/evaluation.md)). Someone determined would get
  further.
- A fresh clone uses an offline hashing embedder for policy search (closer to keyword search than meaning) unless
  you set `EMBEDDING_PROVIDER`. The fraud score is rules only, because the ML model needs the Kaggle data downloaded
  and trained by hand. And LLM cost only shows up for models with a price in `llm.py`, which doesn't include Gemini.
- It's not production. Adjusters type their name instead of logging in, there are no schema migrations, the dashboard
  is one static page, and the free deployment goes to sleep when nobody's using it.

## Run it

```bash
cp .env.example .env            # add GEMINI_API_KEY, or set LLM_PROVIDER=scripted to run offline
docker compose up --build       # Postgres, data setup, API, worker
open http://localhost:8000      # dashboard; API docs at /docs
```

Try `CLM-000006` in the dashboard. It's a staged theft. Click Process, read what each agent found, then approve or
override it.

Tests: `pytest` (76 tests, 21 of them run without Postgres). Evals: `python scripts/eval_graph.py --set hard`.

*ClaimPilot Mutual isn't a real insurer, and the policy wording isn't a real insurance contract.*
