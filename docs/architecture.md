# Architecture and design

[← back to README](../README.md)

This is the long version of how ClaimPilot fits together. The short version: LLMs read the messy parts and
explain things, plain code handles money and the final decision, and a person signs off on anything risky.

## Original design sketch

This is roughly what I drew before I wrote any code. The real graph ended up pretty close to it, which I didn't
expect.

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

Most of these came from one rule I set early. If getting it wrong costs money, the LLM doesn't get to decide it.

| Decision | Why |
|---|---|
| Payouts and policy limits computed in code (`domain/rules.py`), not by the LLM | Money must be exact, repeatable and auditable. LLMs gather facts and explain; they don't do arithmetic on payouts. |
| Same rules engine labels the synthetic data and powers the agents' tools | Policy PDFs, rules and eval labels can never drift apart. |
| Hidden facts live in free text (vehicle use) | Evals measure what the LLM actually adds: reading messy customer descriptions. |
| All denials + payouts > $5,000 + fraud signals + new policies go to a human | Clear, explainable human-in-the-loop policy. |
| LangGraph Postgres checkpointer | A claim waiting days for an adjuster survives restarts and resumes exactly where it paused. |
| `idempotency_key` on claims | Retried API calls don't create duplicate claims. |

## Data

I generated all of it, so there's no real customer data anywhere. It's reproducible too (`--seed 42`), and
"today" is pinned to 2026-12-15 so date rules like late reporting give the same answer every run.

- **3 policy plans** as PDFs (`data/policies/`): Basic (liability only), Standard, Premium (rental, full glass, rideshare)
- **400 customers / vehicles / policies** (active, lapsed, cancelled)
- **300 claims across 20 scenarios** with ground-truth labels:

| Approve | Deny |
|---|---|
| covered collision (small / large), comprehensive, glass (Premium $0 deductible / Standard), total loss, rental (capped / not covered), rideshare on Premium, theft with police report, new-policy-but-legit | no collision / comprehensive coverage, below deductible, outside policy period, late report (>30 days), commercial or racing use, rideshare on Standard, staged theft (fraud), duplicate claim (fraud) |

- **Golden eval set:** 50 claims that cover all 20 scenarios, which I use as the CI gate (`eval_labels.in_golden_set`)
- **Fraud model training data:** Kaggle "Vehicle Insurance Claim Fraud Detection", download manually into `data/fraud/` (gitignored)

## Multi-agent workflow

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

You can swap the model with one line in `.env`: Gemini (free tier), OpenAI, Anthropic, Ollama (local), or
`scripted`. That last one is a fake model built from keyword rules. It's not smart, but it lets tests and CI run the
whole graph without an API key.

### Guardrails

I assumed every agent would get something wrong at some point, and I'd rather plan for it than hope it doesn't. This
table is what happens when it does.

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

Every step goes into `agent_steps` (input, structured output, reasoning, model, tokens, latency), and every tool
call goes into `tool_calls`. So if someone asks "why was this claim denied?" months later, the answer's in the
database. Cost is tracked per run too.

### Try it

```bash
python scripts/run_claim.py CLM-000006     # one claim, prints what every agent did
make eval-graph                            # golden set (50 claims) end to end
python scripts/eval_graph.py --limit 10    # quick run (free-tier friendly)
```

### Scripted-baseline sanity check (standard claims)

| Metric | Scripted baseline |
|---|---|
| Failed runs | 0 |
| Decision accuracy | 100% |
| Payout accuracy | 100% |
| Vehicle-use extraction | 100% |
| Review recall (claims needing a human that got one) | 100% |
| Straight-through rate | 45% |
| Fraud recall | 100% |

Don't read too much into the 100%s. The scripted model is keyword rules and these descriptions are simple, so of
course it gets them right. All this shows is that the plumbing works. The [hard set](evaluation.md) is where the LLM
actually has to beat keywords.

## Human-in-the-loop

When a claim needs a person, the graph stops and waits. It could be a few minutes or a few days, and I didn't want
that to matter.

```
decide ──needs review──► human_review ── interrupt() ──► (graph paused, state in Postgres)
   │                                                        │  adjuster: approve / override
   │                                                        ▼
   └──straight-through────────────────────────────► letter ──► finalize ──► END
```

The pause uses LangGraph's `interrupt()` with `PostgresSaver`, so the state lives in Postgres, not in memory. A
claim can sit there through restarts and deploys, and any process can pick it up again from the exact step
(`resume_claim`).

The adjuster has two choices. `approve` accepts what the agents recommended. `override` sets a new decision or
payout, and they have to write a note saying why. Their input goes through a Pydantic model first.

I didn't want an adjuster to be able to pay anything either. There's a ceiling of vehicle value plus max rental,
and it's checked twice: before resuming and again inside the graph.

Two adjusters can't resolve the same claim, because resuming locks the run atomically. If a claim gets re-run, its
older open review is marked superseded, so there's only ever one pending. The review node also runs a second time on
resume (that's just how `interrupt` works), so the approval insert is idempotent per run.

The letter agent has its own guardrails. If its draft uses a dollar amount the decision didn't produce, leaves out
the payout, or mentions fraud, suspicion or an investigation, it's thrown away and a safe template goes out instead.
The LLM only ever writes `{customer_name}`. The real name gets filled in afterwards, so **customer PII never reaches
the LLM**.

Everything's recorded: `approvals` has who decided, what changed and their notes, and `claim_decisions` has the final
decision and letter.

```bash
python scripts/review.py list                          # claims waiting for an adjuster
python scripts/review.py show CLM-000006               # what every agent found
python scripts/review.py approve CLM-000006 --reviewer you --notes "agree"
python scripts/review.py override CLM-000123 --reviewer you --decision approve --payout 1500 \
    --notes "shop invoice lower than estimate"
```

## Agent tools

There are six LangChain tools (`src/claimpilot/tools/`), and each agent only gets the ones it needs. Every tool
checks its input with Pydantic, logs how long it took, and returns `{"error": ...}` instead of throwing. One bad call
shouldn't take down the whole graph.

| Tool | Used by | What it does |
|---|---|---|
| `get_claim_details` | Intake | Claim, customer description, line items |
| `get_policy_details` | Intake, Coverage | Declarations page + insured vehicle |
| `search_policy_wording` | Coverage | Hybrid RAG over the claimant's own plan, with citations |
| `get_claim_history` | Fraud | Prior claims in 12 months + exact duplicates |
| `score_fraud` | Fraud | Explainable rule signals + optional ML score |
| `check_estimate` | Estimate | Validates the repair estimate, computes payout with the rules engine |

**Policy RAG** (`rag/`)
I split the policy PDFs by their real sections, which I find from font size and bold text. That way a chunk never
runs across two sections, and every passage can cite `PLAN > Section (page)`. Each chunk is embedded with a small
header too, like "Premium Auto Policy | Exclusions", so it doesn't lose its context.

Search is hybrid: pgvector cosine plus Postgres full-text, merged with **weighted Reciprocal Rank Fusion**. Customers
don't use policy words, so there's a small insurance glossary that expands the query ("DoorDash" also searches
commercial use, "hail" also searches comprehensive). Results are always filtered to the claimant's own plan. Ingestion
is keyed by the PDF's SHA-256, so running it twice doesn't duplicate anything.

`EMBEDDING_PROVIDER` picks Gemini or OpenAI embeddings. By default it's a deterministic offline embedder, which isn't
great at meaning, but it means tests and CI don't need a key.

**Fraud scorer** (`fraud/`)
It starts with weighted rule signals, each with a plain-English reason: duplicate claim, new policy, theft with no
police report, high-value theft on a new policy, late report, frequent claimant. On top of that there's an optional
logistic regression trained on Kaggle's `fraud_oracle.csv`. Only about 6% of that data is fraud, so it uses
`class_weight="balanced"`, and I only kept features I can also work out for these claims, mapped into Kaggle's bins.

The final score is 0.75 × rules + 0.25 × model. I weighted the rules higher on purpose, since you can explain them.
"Hard" signals send a claim to a human no matter what the score is. If nobody's trained the model yet, it just runs
on the rules.

**Estimate checker** (`estimate/`)
It checks that the totals add up, that labor rate and hours look normal, the rental rate and days, and whether any
parts don't fit the incident (body panels on a glass claim, say). It also spots a possible total loss. Then it calls
the rules engine, and whatever payout that returns is final. The agents can explain it. They can't change it.

### Tool evals (`make eval`)

| Check | Result |
|---|---|
| RAG hit@3 (15 policy questions, offline embedder) | 15/15 |
| Fraud flag precision / recall (300 claims) | 100% / 100% |
| Estimate decision + payout vs labels (300 claims, true vehicle use) | 300/300 |

These numbers look great, but they should. The data was made with the same rules the tools use. They're here to
catch regressions, not to prove anything. The real test is whether the **LLM agents** pull the right facts out of
messy text and call the tools correctly, and that's in [Evaluation](evaluation.md).

## Database

It's all one Postgres 16 database with pgvector (`db/schema.sql`). I didn't want a separate vector store to run.

- Business: `customers`, `vehicles`, `policy_plans`, `policies`, `claims`, `claim_line_items`, `claim_documents`
- Agents & audit: `workflow_runs`, `agent_steps`, `tool_calls`
- Human-in-the-loop: `approvals`, `claim_decisions`
- RAG: `policy_chunks` (embedding `vector(1536)`, HNSW index)
- Evals: `eval_labels` (never shown to agents)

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
└── tests/                       # rules, ingestion, fraud model, tools, graph, human-in-the-loop, API (76 tests)
```
