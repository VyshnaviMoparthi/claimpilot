from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://claimpilot:claimpilot@localhost:5432/claimpilot"

    # ---- LLM (any LangChain provider; switch with one line in .env) ----
    # google_genai | openai | anthropic | ollama | scripted (offline test double, no API key)
    llm_provider: str = "scripted"
    llm_model: str = Field("gemini-3.5-flash", validation_alias=AliasChoices("LLM_MODEL", "GEMINI_MODEL"))
    llm_temperature: float = 0.0
    llm_timeout_s: int = 60
    llm_max_retries: int = 3
    llm_requests_per_minute: int = 0      # 0 = no limit; set ~12 on Gemini free tier (limit is 15/min)
    max_tool_iterations: int = 4
    max_supervisor_rounds: int = 3
    checkpointer: str = "postgres"        # postgres (durable) | memory (tests)

    google_api_key: str = Field("", validation_alias=AliasChoices("GOOGLE_API_KEY", "GEMINI_API_KEY"))
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434"

    # ---- Embeddings: hashing (offline) | openai | google ----
    embedding_provider: str = "hashing"
    embedding_model: str = "text-embedding-3-small"          # OpenAI embeddings
    google_embedding_model: str = Field("gemini-embedding-001",
                                        validation_alias=AliasChoices("GOOGLE_EMBEDDING_MODEL",
                                                                      "GEMINI_EMBEDDING_MODEL"))

    # ---- API / worker ----
    api_keys: str = ""                    # comma-separated admin keys
    auth_disabled: bool = False           # must be set on purpose to run without keys (local dev only)
    worker_poll_seconds: float = 2.0
    job_max_attempts: int = 3
    job_stuck_minutes: int = 15           # running longer than this = worker died; job is re-queued
    embedded_worker: bool = False         # run the worker as a thread inside the API (single free web service)
    demo_mode: bool = False               # public demo: browse/process/review without a key, with a daily cap
    demo_daily_claim_limit: int = 25      # claims the public can send to the LLM per UTC day
    demo_per_client_limit: int = 5       # per visitor (client IP) per day

    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "claimpilot"


settings = Settings()

# LangChain/LangGraph read LangSmith settings from the process environment, not from our Settings object.
# Export them so `LANGSMITH_TRACING=true` in .env is enough to trace every agent step and tool call.
if settings.langsmith_tracing and settings.langsmith_api_key:
    import os

    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_API_KEY", settings.langsmith_api_key)
    os.environ.setdefault("LANGSMITH_PROJECT", settings.langsmith_project)
