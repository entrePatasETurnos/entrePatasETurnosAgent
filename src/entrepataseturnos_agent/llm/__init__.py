"""LLM provider factory. Adapters are imported lazily so only the selected SDK is loaded."""

from __future__ import annotations

from entrepataseturnos_agent.config import Settings
from entrepataseturnos_agent.llm.port import LLMProvider


def create_provider(settings: Settings) -> LLMProvider:
    # Only the selected provider's key is passed on (Principle II: no cross-provider forwarding).
    key = settings.api_key_for(settings.llm_provider)
    if key is None:  # guarded by load_settings(); kept as a fail-closed check
        raise ValueError(f"no API key configured for provider {settings.llm_provider}")
    if settings.llm_provider == "anthropic":
        from entrepataseturnos_agent.llm.anthropic_adapter import AnthropicProvider

        return AnthropicProvider(key, model=settings.llm_model)
    from entrepataseturnos_agent.llm.openai_adapter import OpenAIProvider

    return OpenAIProvider(key, model=settings.llm_model)


__all__ = ["LLMProvider", "create_provider"]
