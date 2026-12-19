# Running, API and deployment

[← back to README](../README.md)

## Run the whole system

```bash
cp .env.example .env            # add GEMINI_API_KEY, or set LLM_PROVIDER=scripted to run offline
docker compose up --build       # postgres + one-off data setup + API + worker
open http://localhost:8000      # adjuster dashboard   (API docs: /docs)
```

In the dashboard, type a claim id (e.g. `CLM-000006`), click **Process**, watch the agents' findings appear,
then approve or override and read the letter that goes to the customer.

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

## Local development (without Docker)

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

## Deploy for free (Render + Neon)

One free Render web service runs the API, the dashboard **and** the worker (Render's free plan has no background
workers, so `EMBEDDED_WORKER=true` runs it as a thread). Neon's free Postgres includes pgvector and doesn't expire.

1. **Neon** (neon.com, no card needed): create a project, then copy the connection string from
   *Connect* (`postgresql://...neon.tech/neondb?sslmode=require`).
2. **Render** (render.com, sign in with GitHub): *New → Blueprint*, pick this repo. `render.yaml` defines the service.
   When asked, paste:
   - `DATABASE_URL` = the Neon connection string
   - `GEMINI_API_KEY` = your Gemini key
3. Deploy. On first boot `scripts/init_db.py` creates the schema, loads the synthetic data and indexes the policy
   PDFs (about a minute). Later deploys skip what already exists.
4. Open the service URL. Render generated an admin key in `API_KEYS` (Environment tab): enter it in the dashboard
   only if you want to submit new claims or skip the daily cap.

**Public demo mode** (`DEMO_MODE=true`): visitors can browse, process the seeded claims and act as the adjuster,
without a key. New claim submissions need the admin key, and the public can send at most
`DEMO_DAILY_CLAIM_LIMIT` claims to the LLM per day, so a shared link can't burn the Gemini quota.

**Free-tier behaviour to know before a demo:** the service sleeps after 15 minutes without traffic and takes about
a minute to wake, so open the link a minute before you show it. Neon's compute also scales to zero when idle and
wakes on the first query.
