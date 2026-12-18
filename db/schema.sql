-- ClaimPilot database schema (Postgres 16 + pgvector)
-- LangGraph's Postgres checkpointer creates its own tables at startup (checkpoints, checkpoint_writes, ...).

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------- Core business data ----------

CREATE TABLE customers (
    customer_id      TEXT PRIMARY KEY,            -- e.g. CUS-000123
    full_name        TEXT NOT NULL,
    email            TEXT NOT NULL,
    phone            TEXT,
    state            CHAR(2) NOT NULL,
    date_of_birth    DATE NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE vehicles (
    vin              TEXT PRIMARY KEY,
    customer_id      TEXT NOT NULL REFERENCES customers(customer_id),
    make             TEXT NOT NULL,
    model            TEXT NOT NULL,
    year             INT  NOT NULL CHECK (year BETWEEN 1990 AND 2030),
    market_value     NUMERIC(12,2) NOT NULL CHECK (market_value > 0)
);

-- Plan = the policy wording (the PDF the Coverage Agent reads with RAG)
CREATE TABLE policy_plans (
    plan_code        TEXT PRIMARY KEY,            -- BASIC | STANDARD | PREMIUM
    plan_name        TEXT NOT NULL,
    document_path    TEXT NOT NULL,               -- data/policies/<plan>.pdf
    version          TEXT NOT NULL
);

-- Policy = one customer's contract (the "declarations page")
CREATE TABLE policies (
    policy_number        TEXT PRIMARY KEY,        -- e.g. POL-2025-000123
    customer_id          TEXT NOT NULL REFERENCES customers(customer_id),
    vin                  TEXT NOT NULL REFERENCES vehicles(vin),
    plan_code            TEXT NOT NULL REFERENCES policy_plans(plan_code),
    effective_date       DATE NOT NULL,
    expiration_date      DATE NOT NULL,
    status               TEXT NOT NULL CHECK (status IN ('active','lapsed','cancelled')),
    cancelled_date       DATE,
    collision_deductible NUMERIC(10,2),           -- NULL = no collision coverage
    comprehensive_deductible NUMERIC(10,2),       -- NULL = no comprehensive coverage
    liability_limit      NUMERIC(12,2) NOT NULL,
    rental_daily_limit   NUMERIC(8,2),            -- NULL = no rental coverage
    annual_premium       NUMERIC(10,2) NOT NULL,
    CHECK (expiration_date > effective_date)
);
CREATE INDEX idx_policies_customer ON policies(customer_id);

-- ---------- Claims ----------

CREATE TABLE claims (
    claim_id         TEXT PRIMARY KEY,            -- e.g. CLM-000123
    policy_number    TEXT NOT NULL REFERENCES policies(policy_number),
    incident_date    DATE NOT NULL,
    reported_date    DATE NOT NULL,
    incident_type    TEXT NOT NULL CHECK (incident_type IN
                       ('collision','theft','vandalism','weather','glass','fire','animal')),
    incident_state   CHAR(2) NOT NULL,
    description      TEXT NOT NULL,               -- free text from the customer (FNOL); Intake Agent extracts
                                                  -- facts like vehicle use (personal/rideshare/commercial/racing)
    police_report    BOOLEAN NOT NULL DEFAULT false,
    claimed_amount   NUMERIC(12,2) NOT NULL CHECK (claimed_amount >= 0),
    rental_days      INT NOT NULL DEFAULT 0,
    status           TEXT NOT NULL DEFAULT 'received' CHECK (status IN
                       ('received','in_review','awaiting_approval','approved','denied','closed','error')),
    idempotency_key  TEXT UNIQUE,                 -- stops the same submission creating 2 claims
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (reported_date >= incident_date)
);
CREATE INDEX idx_claims_policy ON claims(policy_number);
CREATE INDEX idx_claims_status ON claims(status);

CREATE TABLE claim_line_items (                   -- the repair shop estimate
    line_id          BIGSERIAL PRIMARY KEY,
    claim_id         TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    category         TEXT NOT NULL CHECK (category IN ('parts','labor','paint','glass','towing','rental','other')),
    description      TEXT NOT NULL,
    quantity         NUMERIC(8,2) NOT NULL DEFAULT 1,
    unit_price       NUMERIC(10,2) NOT NULL
);

CREATE TABLE claim_documents (
    document_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id         TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    doc_type         TEXT NOT NULL,               -- photo | estimate_pdf | police_report | other
    storage_uri      TEXT NOT NULL,
    uploaded_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- New claims submitted through the API get ids from this sequence (seeded claims use CLM-000001..)
CREATE SEQUENCE claim_number_seq START 500001;

-- ---------- Processing queue ----------
-- Postgres as a job queue: workers take jobs with FOR UPDATE SKIP LOCKED, so any number of worker
-- processes can run safely without double-processing a claim. No extra broker needed.
CREATE TABLE claim_jobs (
    job_id           BIGSERIAL PRIMARY KEY,
    claim_id         TEXT NOT NULL REFERENCES claims(claim_id),
    status           TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed')),
    attempts         INT NOT NULL DEFAULT 0,
    available_at     TIMESTAMPTZ NOT NULL DEFAULT now(),   -- retry backoff
    result           TEXT,                                 -- awaiting_approval | approved | denied
    error            TEXT,
    worker_id        TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at       TIMESTAMPTZ,
    finished_at      TIMESTAMPTZ
);
CREATE INDEX idx_jobs_ready ON claim_jobs (available_at) WHERE status = 'queued';
-- at most one active job per claim
CREATE UNIQUE INDEX uq_jobs_active_claim ON claim_jobs (claim_id) WHERE status IN ('queued','running');

-- ---------- Agent observability & human-in-the-loop ----------

-- One row per graph execution (a claim can be re-run)
CREATE TABLE workflow_runs (
    run_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id         TEXT NOT NULL REFERENCES claims(claim_id),
    thread_id        TEXT NOT NULL,               -- LangGraph thread id (links to checkpoints)
    graph_version    TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('running','interrupted','completed','failed','superseded')),
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ,
    total_tokens     INT DEFAULT 0,
    total_cost_usd   NUMERIC(10,5) DEFAULT 0,
    llm_calls        INT DEFAULT 0,
    error            TEXT
);
CREATE INDEX idx_runs_claim ON workflow_runs(claim_id);

-- One row per agent step: the audit trail ("why did the system decide this?")
CREATE TABLE agent_steps (
    step_id          BIGSERIAL PRIMARY KEY,
    run_id           UUID NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    agent_name       TEXT NOT NULL,               -- intake | supervisor | coverage | fraud | estimate | letter
    input            JSONB,
    output           JSONB,                       -- the agent's structured (Pydantic) result
    reasoning        TEXT,                        -- short explanation shown to the adjuster
    model            TEXT,
    prompt_tokens    INT,
    completion_tokens INT,
    llm_calls        INT DEFAULT 0,
    latency_ms       INT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_steps_run ON agent_steps(run_id);

CREATE TABLE tool_calls (
    call_id          BIGSERIAL PRIMARY KEY,
    step_id          BIGINT NOT NULL REFERENCES agent_steps(step_id) ON DELETE CASCADE,
    tool_name        TEXT NOT NULL,
    arguments        JSONB,
    result           JSONB,
    success          BOOLEAN NOT NULL,
    latency_ms       INT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Human adjuster queue + decisions
CREATE TABLE approvals (
    approval_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id         TEXT NOT NULL REFERENCES claims(claim_id),
    run_id           UUID NOT NULL UNIQUE REFERENCES workflow_runs(run_id),  -- one approval per run (idempotent)
    reason_for_review TEXT NOT NULL,              -- e.g. "payout > $5,000", "fraud score 0.82"
    recommended_decision TEXT NOT NULL CHECK (recommended_decision IN ('approve','deny')),
    recommended_payout NUMERIC(12,2),
    status           TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','overridden','superseded')),
    reviewer         TEXT,
    final_payout     NUMERIC(12,2),
    reviewer_notes   TEXT,
    requested_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at       TIMESTAMPTZ
);
CREATE INDEX idx_approvals_pending ON approvals(status) WHERE status = 'pending';

-- Final outcome per claim
CREATE TABLE claim_decisions (
    claim_id         TEXT PRIMARY KEY REFERENCES claims(claim_id),
    decision         TEXT NOT NULL CHECK (decision IN ('approve','deny')),
    payout_amount    NUMERIC(12,2) NOT NULL DEFAULT 0,
    decided_by       TEXT NOT NULL,               -- 'auto' or adjuster id
    denial_reason    TEXT,
    letter_text      TEXT,
    decided_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- RAG over policy wording ----------

CREATE TABLE policy_chunks (
    chunk_id         BIGSERIAL PRIMARY KEY,
    plan_code        TEXT NOT NULL REFERENCES policy_plans(plan_code),
    section          TEXT NOT NULL,               -- e.g. "Part D - Collision", "Exclusions"
    page             INT,
    chunk_index      INT NOT NULL,                -- order within the plan document
    content          TEXT NOT NULL,               -- text shown to the LLM (with citation)
    embed_text       TEXT NOT NULL,               -- content + "Plan | Section" header, used for embedding
    content_tsv      tsvector GENERATED ALWAYS AS (to_tsvector('english', embed_text)) STORED,
    embedding        vector(1536) NOT NULL,
    embedding_model  TEXT NOT NULL,
    doc_sha256       TEXT NOT NULL,               -- re-ingest only when the PDF changes
    UNIQUE (plan_code, chunk_index)
);
CREATE INDEX idx_chunks_embedding ON policy_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX idx_chunks_tsv ON policy_chunks USING gin (content_tsv);
CREATE INDEX idx_chunks_plan ON policy_chunks(plan_code);

-- ---------- Evaluation ----------

-- Ground truth for synthetic claims (never shown to agents; used only by evals)
CREATE TABLE eval_labels (
    claim_id           TEXT PRIMARY KEY REFERENCES claims(claim_id),
    scenario           TEXT NOT NULL,             -- e.g. covered_collision, lapsed_policy
    expected_decision  TEXT NOT NULL CHECK (expected_decision IN ('approve','deny')),
    expected_payout    NUMERIC(12,2) NOT NULL,
    needs_human_review BOOLEAN NOT NULL,
    is_fraud           BOOLEAN NOT NULL,
    true_vehicle_use   TEXT NOT NULL,             -- hidden fact the Intake Agent must extract from text
    reason             TEXT NOT NULL,
    in_golden_set      BOOLEAN NOT NULL DEFAULT false,
    eval_set           TEXT NOT NULL DEFAULT 'standard'   -- standard | hard (messy real-world wording)
);
