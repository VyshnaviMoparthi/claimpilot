# Running, API and deployment

[← back to README](../README.md)

I wanted this to run like a real service, but I also didn't want to pay for anything. That's why the queue is
Postgres instead of a separate broker, and why the deploy fits on free tiers. Total cost: zero. Here's how to run it, what the API
does, and how I deployed it.

## Run the whole system

```bash
cp .env.example .env            # add GEMINI_API_KEY, or set LLM_PROVIDER=scripted to run offline
docker compose up --build       # postgres + one-off data setup + API + worker
open http://localhost:8000      # adjuster dashboard   (API docs: /docs)
```

Type a claim id like `CLM-000006` into the dashboard and click **Process**. You'll see each agent's findings show up,
then you can approve or override, and read the letter the customer would get.

![Adjuster dashboard](dashboard.png)

## API, worker and dashboard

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
| `GET /api/info` | Model, auth and demo settings the dashboard needs |
| `GET /health` | Liveness + DB check, and nothing else |

### How the pieces behave

A few things I cared about here, mostly so it doesn't fall over or leak data:

The queue is just Postgres. Workers grab jobs with `FOR UPDATE SKIP LOCKED`, so you can run as many as you like
(`--scale worker=3`) and no claim ever gets processed twice. No Redis, no broker. Failed jobs retry with backoff. If
a worker crashes mid-claim, its job goes back in the queue, and a unique index makes sure a claim never has two active
jobs at once. On SIGTERM a worker finishes the claim it's on, then stops.

Auth fails closed. No `API_KEYS`? No access, unless you've set `AUTH_DISABLED=true` on purpose for local work
(Docker Compose does that for you). Keys are compared in constant time. Every response carries a request id, and
errors come back as plain 404, 409 or 422.

Metrics keep agent time apart from adjuster wait time. Otherwise a claim that sat in the queue all day would make
the model look slow, and it isn't.

The dashboard is one static page the API serves, with no build step. Its JS and CSS are separate files so a strict
Content-Security-Policy can block inline scripts, and all customer text is HTML-escaped. The admin key only lives in
the browser tab's session storage.

The Docker image runs as a non-root user and has a healthcheck. You can run `up` as many times as you want, since
seeding skips data that's already there. On every push, CI builds the image, starts the whole stack and sends a claim
through it over HTTP.

## Local development (without Docker)

```bash
cp .env.example .env     # add a free GEMINI_API_KEY from aistudio.google.com (or use LLM_PROVIDER=scripted)
make install       # pinned deps from requirements-dev.lock, then the package
make up            # Postgres (pgvector)
make data          # policy PDFs + synthetic claims
make seed          # load into Postgres
make ingest        # chunk + embed policy PDFs into pgvector
make train         # optional: fraud model (needs data/fraud/fraud_oracle.csv from Kaggle)
make eval          # tool-level evals
make run CLAIM=CLM-000001   # run one claim through the agents
make api           # API + dashboard on http://localhost:8000   (and in another terminal: make worker)
make test          # unit, integration, graph, human-in-the-loop, API tests
make lock          # re-pin dependencies (uv)
```

## Deploy for free (Render + Neon)

This is the setup I used. It costs nothing, but there are a couple of free-tier quirks you'll want to know about.

A single free Render web service runs the API, the dashboard **and** the worker. Render's free plan doesn't include
background workers, so `EMBEDDED_WORKER=true` runs the worker as a thread inside the web service. The database is
Neon's free Postgres, which has pgvector and doesn't expire.

1. **Neon** (neon.com, no card needed): create a project, then copy the connection string from
   *Connect* (`postgresql://...neon.tech/neondb?sslmode=require`).
2. **Render** (render.com, sign in with GitHub): *New → Blueprint*, pick this repo. `render.yaml` defines the service.
   When it asks, paste:
   - `DATABASE_URL` = the Neon connection string
   - `GEMINI_API_KEY` = your Gemini key
3. Deploy. The first boot runs `scripts/init_db.py`, which creates the schema, loads the synthetic data and indexes
   the policy PDFs. It takes about a minute, and later deploys skip whatever's already there.
4. Open the service URL. Render generates an admin key in `API_KEYS` (Environment tab). You only need it in the
   dashboard to submit new claims or get past the daily limit.

With `DEMO_MODE=true`, anyone with the link can browse, process the seeded claims and act as the adjuster, no key
needed. Submitting new claims still needs the admin key. That's on purpose. The public can send at most `DEMO_DAILY_CLAIM_LIMIT` claims a
day to the LLM, and `DEMO_PER_CLIENT_LIMIT` per visitor, so one person can't use up the Gemini quota for everyone.

One thing before a demo: the free tier sleeps. After 15 minutes with no traffic, it needs about a minute to wake
up, so I'd open the link a minute early. Neon sleeps too, but it wakes on the first query.
