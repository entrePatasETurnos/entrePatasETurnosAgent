"""Shared fixtures. Tests never read a real .env; they only use decoy values."""

from collections.abc import Iterator

import pytest

AGENT_ENV_VARS = (
    "LLM_PROVIDER",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "AGENT_VERIFY_CREDENTIALS",
    "LOG_LEVEL",
)


@pytest.fixture(autouse=True)
def clean_agent_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Isolate every test from agent settings present in the developer's shell."""
    for name in AGENT_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    yield
