"""Model factory. The whole system is provider-agnostic: agents only see a LangChain chat model.

.env examples
  LLM_PROVIDER=google_genai  LLM_MODEL=gemini-3.5-flash   GOOGLE_API_KEY=...   (free tier)
  LLM_PROVIDER=openai        LLM_MODEL=gpt-4o-mini        OPENAI_API_KEY=...
  LLM_PROVIDER=anthropic     LLM_MODEL=claude-haiku-4-5   ANTHROPIC_API_KEY=...
  LLM_PROVIDER=ollama        LLM_MODEL=qwen2.5:7b         (local, free)
  LLM_PROVIDER=scripted                                    (offline test double for CI)
"""
from __future__ import annotations

from langchain_core.language_models import BaseChatModel

from .config import settings

# USD per 1M tokens (input, output) for cost tracking. Unknown models are recorded as $0.
PRICES = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
}


_rate_limiter = None


def _limiter():
    """One shared limiter for all agents, so parallel workers can't burst past a provider quota."""
    global _rate_limiter
    if settings.llm_requests_per_minute and _rate_limiter is None:
        from langchain_core.rate_limiters import InMemoryRateLimiter
        _rate_limiter = InMemoryRateLimiter(requests_per_second=settings.llm_requests_per_minute / 60,
                                            check_every_n_seconds=0.2, max_bucket_size=1)
    return _rate_limiter


def get_chat_model(role: str) -> BaseChatModel:
    """role = intake | supervisor | coverage | fraud | estimate. Lets you use a bigger model for
    one agent later (e.g. coverage) without touching agent code."""
    p = settings.llm_provider
    if p == "scripted":
        from .agents.scripted import ScriptedChatModel
        return ScriptedChatModel(role=role)

    from langchain.chat_models import init_chat_model
    kwargs: dict = {"temperature": settings.llm_temperature, "max_retries": settings.llm_max_retries}
    if p == "openai":
        kwargs.update(api_key=settings.openai_api_key, timeout=settings.llm_timeout_s)
    elif p == "google_genai":
        kwargs.update(google_api_key=settings.google_api_key, timeout=settings.llm_timeout_s)
    elif p == "anthropic":
        kwargs.update(api_key=settings.anthropic_api_key, timeout=settings.llm_timeout_s)
    elif p == "ollama":
        kwargs = {"temperature": settings.llm_temperature, "base_url": settings.ollama_base_url}
    else:
        raise ValueError(f"unknown LLM_PROVIDER {p!r}")
    if _limiter():
        kwargs["rate_limiter"] = _limiter()
    return init_chat_model(settings.llm_model, model_provider=p, **kwargs)


def model_name() -> str:
    return "scripted" if settings.llm_provider == "scripted" else f"{settings.llm_provider}:{settings.llm_model}"


def cost_usd(prompt_tokens: int, completion_tokens: int) -> float:
    pin, pout = PRICES.get(settings.llm_model, (0.0, 0.0))
    return round((prompt_tokens * pin + completion_tokens * pout) / 1_000_000, 6)


def cost_tracked() -> bool:
    """True only when we know the model's price; otherwise report tokens, not a misleading $0."""
    return settings.llm_provider == "scripted" or settings.llm_model in PRICES
