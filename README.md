# ClaimPilot

[![CI](https://github.com/VyshnaviMoparthi/claimpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/VyshnaviMoparthi/claimpilot/actions/workflows/ci.yml)

A production-style **multi-agent system for auto insurance claims**, built with LangGraph.
A supervisor agent routes each claim to specialist agents (coverage, fraud, estimate). Hard money rules
run in code, and any risky decision pauses for a human adjuster before it is final.

> Status: **Step 7 of 8 — evaluation, safety gate and tracing** ✅

## Architecture

```
Claim submitted (FastAPI)
   ↓
Intake Agent ─ extracts facts from free text (e.g. was the car used for Uber / delivery / racing?)
   ↓
Supervisor Agent ─ plans which workers to call
   ├─ Coverage Agent  → RAG over policy PDFs (pgvector)
   ├─ Fraud Agent     → rule signals + ML score + claim history
   └─ Estimate Agent  → validates repair estimate, calls rules engine for payout
   ↓
Decision ─ rules engine decides if a human must review
   ├─ straight-through → auto-approve
   └─ interrupt() → adjuster approves / rejects / edits   (state saved in Postgres checkpointer)
   ↓
Letter Agent → customer decision letter
   ↓
Audit trail: workflow_runs → agent_steps → tool_calls
```

### Key design decisions

| Decision | Why |
|---|---|
| Payouts and policy limits computed in code (`domain/rules.py`), not by the LLM | Money must be exact, repeatable and auditable. LLMs gather facts and explain; they don't do arithmetic on payouts. |
| Same rules engine labels the synthetic data and powers the agents' tools | Policy PDFs, rules and eval labels can never drift apart. |
| Hidden facts live in free text (vehicle use) | Evals measure what the LLM actually adds: reading messy customer descriptions. |
| All denials + payouts > $5,000 + fraud signals + new policies go to a human | Clear, explainable human-in-the-loop policy. |
| LangGraph Postgres checkpointer | A claim waiting days for an adjuster survives restarts and resumes exactly where it paused. |
| `idempotency_key` on claims | Retried API calls don't create duplicate claims. |

## Data

All data is synthetic and reproducible (`--seed 42`). "Today" is fixed at 2026-12-15.

- **3 policy plans** as PDFs (`data/policies/`): Basic (liability only), Standard, Premium (rental, full glass, rideshare)
- **400 customers / vehicles / policies** (active, lapsed, cancelled)
- **300 claims across 20 scenarios** with ground-truth labels:

| Approve | Deny |
|---|---|
| covered collision (small / large), comprehensive, glass (Premium $0 deductible / Standard), total loss, rental (capped / not covered), rideshare on Premium, theft with police report, new-policy-but-legit | no collision / comprehensive coverage, below deductible, outside policy period, late report (>30 days), commercial or racing use, rideshare on Standard, staged theft (fraud), duplicate claim (fraud) |

- **Golden eval set:** 50 claims covering all 20 scenarios (`eval_labels.in_golden_set`)
- **Fraud model training data (step 3):** Kaggle "Vehicle Insurance Claim Fraud Detection" — download manually into `data/fraud/` (gitignored)

## Run the whole system

```bash
cp .env.example .env            # add GEMINI_API_KEY, or set LLM_PROVIDER=scripted to run offline
docker compose up --build       # postgres + one-off data setup + API + worker
open http://localhost:8000      # adjuster dashboard   (API docs: /docs)
```

In the dashboard, type a claim id (e.g. `CLM-000006`), click **Process**, watch the agents' findings appear,
then approve or override and read the letter that goes to the customer.

![Adjuster dashboard](docs/dashboard.png)

## Evaluation (step 7)

The standard claims say "Uber" or "DoorDash" outright, so even keyword matching scores 100% on them.
That proves nothing about the LLM. So there is a **hard set** of 37 claims written the way customers
actually write (`scripts/hard_cases.py`):

| Category | Example | Why it's hard |
|---|---|---|
| implicit | "I had a paying passenger in the back that the app matched me with" | rideshare, no keyword |
| distractor | "I **used to** drive for Uber but stopped last year… on my way to the dentist" | keyword present, use is personal |
| messy | "was doin ubr eats runs n somebody hit me at the light" | typos and slang |
| parked | "I park it there between my food-order drop-off shifts" | regular use mentioned indirectly |

In 20 of the 37, the hidden vehicle use flips the coverage decision.

### Results (Gemini 3.5 Flash-Lite, free tier)

| | Keyword baseline | Gemini |
|---|---|---|
| Intake: vehicle-use extraction | 2/37 (5%) | **36/37 (97%)** (37/37 on another day) |
| ↳ implicit / distractor / messy / parked | 0/15 · 0/12 · 1/6 · 1/4 | 15/15 · 12/12 · 6/6 · 3/4 |
| Avg confidence when wrong | 0.90 (confidently wrong) | 0.90 (its one miss was confident too) |
| End-to-end decision accuracy | 4/37 (11%) | **36/37 (97%)** |
| **Unsafe auto-decisions** (wrong decision, no human) | **20** | **1 → 0** after the fix below |
| Review recall | 0% | 95% → 100% |

Full report: [`evals/REPORT.md`](evals/REPORT.md). The first full run stopped after 22 claims when the free
tier's **daily** quota (500 requests) ran out; those runs failed closed (no decision, worker retries), which is
the intended behaviour. The numbers above are from the complete re-run the next day.

### What the evals changed

- **Unsafe auto-decisions is the metric that matters.** Every denial goes to a human, so a wrong *denial* is
  always caught; the real risk is a wrong *approval* that pays out automatically. The keyword baseline made
  20 of those; the CI gate now fails the build if this is ever above 0.
- **LLM calls per claim: 12.2 → 8.9 (−27%)**, measured on the hard set. The supervisor now asks the LLM only
  for the first plan (later steps are fully determined by the rules), and single-tool agents skip a redundant
  "anything else?" turn.
- **Fraud agent stayed in its lane:** it flagged a rideshare claim as fraud; the prompt now says coverage
  questions belong to other specialists.
- **Second check before automatic approval:** the full run found one unsafe auto-decision. Intake read
  "slick tires I run on weekends at the circuit" as personal use and the claim was paid with no human. The
  only path with no human is automatic approval, so that path now gets a second, deliberately broad LLM read
  of the description (`verify_approval`). Any sign of non-personal use, or a failed check, goes to a human.
  It costs about one extra call, on automatic approvals only. Targeted Gemini re-run (the missed claim + the
  12 distractor claims, which are genuinely personal but mention Uber, DoorDash, etc.): **unsafe
  auto-decisions 1 → 0**, the racing claim was caught by the second check, and 8 of 12 distractors still went
  straight through (62%).
- **LLM answers vary between runs:** the same hard set scored 37/37 on intake one day and 36/37 the next.
  One good run is not proof, which is why the safety gate exists.
- **Defense in depth worked:** on "I was *following* a DoorDash driver", the coverage agent disagreed with the
  rules engine, and the disagreement guardrail sent it to a human.

### Run the evals

```bash
python scripts/eval_intake.py --set hard          # component eval: one LLM call per claim
python scripts/eval_graph.py --set hard           # end to end
python scripts/eval_graph.py --gate               # CI safety gate (golden set)
```

The **LLM eval** GitHub workflow runs the baseline and Gemini side by side and commits `evals/REPORT.md`.

### Tracing (LangSmith)

Set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` (free account) in `.env`. Every claim becomes one trace
with each agent, prompt, tool call and token count, tagged with the claim id and the audit `run_id`, so a trace
and the `agent_steps` rows for the same run can be matched.

## API, worker and dashboard (step 6)

```
client ─► FastAPI ──insert──► claims + claim_jobs (Postgres) ◄──SKIP LOCKED── worker(s) ─► agent graph
              │                                                                   │
              └──── /api/reviews ◄──── approvals (paused runs) ◄──────────────────┘
```

| Endpoint | What it does |
|---|---|
| `POST /api/claims` | Submit a claim (FNOL). Validated; `Idempotency-Key` header makes retries safe; queued for the agents |
| `POST /api/claims/{id}/process` | Queue an existing claim (409 if already queued or waiting for an adjuster) |
| `GET /api/claims/{id}` | Claim, every agent step with reasoning/latency/tokens, review request, final decision and letter |
| `GET /api/reviews` | Adjuster queue |
| `POST /api/reviews/{id}` | Approve or override; resumes the paused graph |
| `GET /api/metrics` | Straight-through rate, override rate, agent time vs human review time, tokens, cost, queue depth |
| `GET /health` | Liveness + DB check |

**Production details**

- **Postgres job queue** (`FOR UPDATE SKIP LOCKED`): run any number of workers (`--scale worker=3`) with no
  double-processing and no extra broker. Failed jobs retry with exponential backoff; jobs left `running`
  by a crashed worker are re-queued; one active job per claim is enforced by a unique index.
- **Workers shut down gracefully** on SIGTERM and finish the claim they're on.
- **API keys** (`X-API-Key`, constant-time compare), request ids on every response, clean 404/409/422 errors.
- **Metrics separate agent time from human wait time**, so a claim that waited a day for an adjuster
  doesn't look like a slow model.
- **Dashboard** is one static page served by the API (no build step); all customer text is HTML-escaped.
- **Docker:** non-root image with a healthcheck; seeding is idempotent so `up` is safe to repeat.
  CI builds the image and runs a claim through the full stack over HTTP.

## Human-in-the-loop (step 5)

```
decide ──needs review──► human_review ── interrupt() ──► (graph paused, state in Postgres)
   │                                                        │  adjuster: approve / override
   │                                                        ▼
   └──straight-through────────────────────────────► letter ──► finalize ──► END
```

- **Durable pause:** LangGraph `interrupt()` + `PostgresSaver`. A claim can wait days for an adjuster and
  survive restarts and deploys; any process resumes it from the exact step (`resume_claim`).
- **Adjuster actions:** `approve` (accept the recommendation) or `override` (new decision and/or payout,
  notes required). Input is a validated Pydantic model.
- **Payout ceiling:** even an adjuster can't pay more than vehicle value + max rental; checked before resume
  and again inside the graph.
- **Concurrency-safe:** resuming atomically claims the run, so two adjusters can't resolve the same claim;
  re-running a claim supersedes its older open review, so only one review is ever pending.
- **Idempotent:** the review node runs again on resume (that's how `interrupt` works), and the approval
  insert is idempotent per run.
- **Letter agent** with guardrails. The draft is rejected and replaced by a safe template if it:
  uses a dollar amount that isn't in the decision, leaves out the payout, or mentions fraud, suspicion or
  investigations. The LLM writes `{customer_name}` and the real name is filled in afterwards, so **customer
  PII never reaches the LLM**.
- Full trail: `approvals` (who decided, what changed, notes), `claim_decisions` (final decision + letter).

```bash
python scripts/review.py list                          # claims waiting for an adjuster
python scripts/review.py show CLM-000006               # what every agent found
python scripts/review.py approve CLM-000006 --reviewer you --notes "agree"
python scripts/review.py override CLM-000123 --reviewer you --decision approve --payout 1500 \
    --notes "shop invoice lower than estimate"
```

## Multi-agent workflow (step 4)

```
START → intake → supervisor ──Send (parallel)──► coverage ─┐
                    ▲  │                    ├──► fraud ────┤
                    │  │                    └──► estimate ─┤
                    └──┼───────────────────────────────────┘
                       └──► decide (code) → [human_review] → letter → finalize → END
```

| Node | Type | Job |
|---|---|---|
| intake | LLM, structured output | Loads claim/policy (code), then extracts **vehicle use** with a quoted evidence span + confidence, and red flags |
| supervisor | LLM, structured output | Picks the next specialists; independent ones run **in parallel** via `Send` |
| coverage | LLM + tools | Searches the policy wording, decides covered / exclusions, cites passages |
| fraud | LLM + tools | Reviews fraud score and claim history, explains risk |
| estimate | LLM + tool | Runs the estimate checker with intake's vehicle use and fraud's duplicate flag |
| decide | **plain code** | Rules engine makes the decision and payout, then decides if a human must review |

**Model-agnostic:** one line in `.env` switches between Gemini (free tier), OpenAI, Anthropic, Ollama (local) or
`scripted`, an offline keyword-rule stand-in so tests and CI run the full graph with no API key.

### Guardrails

| Risk | Guardrail |
|---|---|
| Supervisor skips work, loops, or calls things in the wrong order | Output validated: required specialists enforced, repeats dropped, estimate waits for fraud (needs duplicate flag), rounds capped |
| Supervisor LLM down or rate-limited | Falls back to a fixed safe plan |
| A specialist crashes or times out | Error recorded, claim still completes, **forced to human review** |
| Coverage agent invents a citation | Citations checked against what the search tool actually returned; invented ones removed and flagged |
| Coverage agent and rules engine disagree | Sent to a human with the reason |
| Fraud agent talks itself out of a flag | Agent can escalate, **never clear**, a claim the scoring tool flagged |
| Estimate agent passes wrong arguments or skips the tool | Payout recomputed in code with the right inputs |
| LLM does arithmetic on money | Never: payouts only come from the rules engine |
| PII sent to the LLM | Data minimization: agents see incident facts, not name, email or date of birth |
| Runaway tool loops | Hard cap on tool iterations per agent |

Every step is written to `agent_steps` (input, structured output, reasoning, model, tokens, latency) and every
tool call to `tool_calls`, so any decision can be explained later. Cost is tracked per run.

### Try it

```bash
python scripts/run_claim.py CLM-000006     # one claim, prints what every agent did
make eval-graph                            # golden set (50 claims) end to end
python scripts/eval_graph.py --limit 10    # quick run (free-tier friendly)
```

### End-to-end eval (scripted baseline, all 300 claims)

| Metric | Scripted baseline |
|---|---|
| Failed runs | 0 |
| Decision accuracy | 100% |
| Payout accuracy | 100% |
| Vehicle-use extraction | 100% |
| Review recall (claims needing a human that got one) | 100% |
| Straight-through rate | 45% |
| Fraud recall | 100% |

The scripted model is keyword rules, and the synthetic descriptions are simple, so it scores perfectly.
This proves the plumbing. The hard set in step 7 is where the LLM has to beat the keyword baseline (see Evaluation).

## Agent tools (step 3)

Six LangChain tools (`src/claimpilot/tools/`), grouped per agent. Each validates input with Pydantic,
logs latency, and returns `{"error": ...}` instead of raising, so one bad call can't crash the graph.

| Tool | Used by | What it does |
|---|---|---|
| `get_claim_details` | Intake | Claim, customer description, line items |
| `get_policy_details` | Intake, Coverage | Declarations page + insured vehicle |
| `search_policy_wording` | Coverage | Hybrid RAG over the claimant's own plan, with citations |
| `get_claim_history` | Fraud | Prior claims in 12 months + exact duplicates |
| `score_fraud` | Fraud | Explainable rule signals + optional ML score |
| `check_estimate` | Estimate | Validates the repair estimate, computes payout with the rules engine |

**Policy RAG** (`rag/`)
- PDF sections detected from font size and weight → chunks never cross sections, and every passage cites `PLAN > Section (page)`
- Contextual chunk headers ("Premium Auto Policy | Exclusions") are embedded with the text
- Hybrid search: pgvector cosine + Postgres full-text, fused with **weighted Reciprocal Rank Fusion**
- Insurance glossary query expansion ("DoorDash" → commercial use, "hail" → comprehensive)
- Always filtered to the claimant's plan; idempotent ingestion by PDF SHA-256
- OpenAI embeddings when `OPENAI_API_KEY` is set; otherwise a deterministic offline embedder (tests and CI need no API key)

**Fraud scorer** (`fraud/`)
- Rule signals with weights and plain-English details: duplicate claim, new policy, theft without police report, high-value theft on a new policy, delayed report, frequent claimant
- Optional ML model: logistic regression trained on Kaggle `fraud_oracle.csv` (~6% fraud, `class_weight="balanced"`), using only features we can also derive for our own claims, mapped into Kaggle's bins
- Combined score = 0.75 × rules + 0.25 × model; "hard" signals always force human review
- Runs on rules only if no model has been trained yet

**Estimate checker** (`estimate/`)
- Checks: totals match, labor rate range, labor hours, rental rate and days, parts that don't fit the incident type (e.g. body parts on a glass claim), possible total loss
- Then calls the rules engine. The payout it returns is authoritative: agents explain it, they don't recalculate it.

### Tool evals (`make eval`)

| Check | Result |
|---|---|
| RAG hit@3 (15 policy questions, offline embedder) | 15/15 |
| Fraud flag precision / recall (300 claims) | 100% / 100% |
| Estimate decision + payout vs labels (300 claims, true vehicle use) | 300/300 |

These are tool-level checks on synthetic data designed with the same rules, so high scores are expected.
They are regression guards. The real test comes in step 7: whether the **LLM agents** extract facts
from free text and call the tools correctly.

## Database

`db/schema.sql` — Postgres 16 + pgvector

- Business: `customers`, `vehicles`, `policy_plans`, `policies`, `claims`, `claim_line_items`, `claim_documents`
- Agents & audit: `workflow_runs`, `agent_steps`, `tool_calls`
- Human-in-the-loop: `approvals`, `claim_decisions`
- RAG: `policy_chunks` (embedding `vector(1536)`, HNSW index)
- Evals: `eval_labels` (never shown to agents)

## Quick start

```bash
cp .env.example .env     # add a free GOOGLE_API_KEY from aistudio.google.com (or use LLM_PROVIDER=scripted)
make install       # pip install -e ".[data,dev]"
make up            # Postgres (pgvector)
make data          # policy PDFs + synthetic claims
make seed          # load into Postgres
make ingest        # chunk + embed policy PDFs into pgvector
make train         # optional: fraud model (needs data/fraud/fraud_oracle.csv from Kaggle)
make eval          # tool-level evals
make run CLAIM=CLM-000001   # run one claim through the agents
make api          # API + dashboard on http://localhost:8000   (and in another terminal: make worker)
make test          # unit, integration, graph, human-in-the-loop, API tests
```

## Project layout

```
claimpilot/
├── db/schema.sql
├── data/policies/*.pdf          # generated policy wording
├── data/seed/*.jsonl            # generated customers, policies, claims, labels
├── scripts/
│   ├── policy_wording.py        # policy text (matches the rules engine)
│   ├── generate_policies.py, generate_claims.py, seed_db.py
│   ├── ingest_policies.py, train_fraud_model.py
│   ├── run_claim.py, review.py  # run a claim; adjuster CLI
│   ├── hard_cases.py            # 37 messy real-world claim descriptions
│   └── eval_tools.py, eval_intake.py, eval_graph.py, eval_report.py
├── src/claimpilot/
│   ├── config.py, db.py         # settings, Postgres pool
│   ├── repository.py            # all SQL
│   ├── domain/                  # models + deterministic rules engine
│   ├── rag/                     # embeddings, PDF ingestion, hybrid retriever
│   ├── fraud/                   # rule signals, ML model, combined scorer
│   ├── estimate/                # estimate validation + payout
│   ├── tools/                   # LangChain tools for the agents
│   ├── agents/                  # schemas, prompts, tool loop, nodes, scripted test model
│   ├── llm.py                   # provider-agnostic model factory + cost tracking
│   ├── graph.py, runner.py      # LangGraph workflow, run / pause / resume
│   ├── checkpoint.py            # Postgres checkpointer (durable state)
│   ├── audit.py                 # workflow_runs / agent_steps / tool_calls / approvals
│   ├── jobs.py, worker.py       # Postgres job queue + worker process
│   └── api/                     # FastAPI app + dashboard (static/index.html)
└── tests/                       # rules, ingestion, fraud model, tools, graph, human-in-the-loop, API (65 tests)
```

## Roadmap

1. ✅ Architecture
2. ✅ Data model + synthetic data
3. ✅ Tools: policy RAG, fraud scorer, estimate checker
4. ✅ LangGraph supervisor + worker agents
5. ✅ Human-in-the-loop with Postgres checkpointer + letter agent
6. ✅ FastAPI + worker queue + adjuster dashboard + Docker
7. ✅ Hard eval set, component + end-to-end evals, CI safety gate, LangSmith tracing
8. Docker, CI (GitHub Actions), cloud deploy, demo video

*ClaimPilot Mutual is a fictional insurer. Policy wording is not a real insurance contract.*
