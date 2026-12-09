"""Contract for the LLMProvider port (data-model.md)."""

from collections.abc import AsyncIterator, Sequence

import pytest

from entrepataseturnos_agent.llm.port import (
    ExchangeItem,
    LLMProvider,
    ModelTurn,
    ProviderAuthError,
    ProviderError,
    ProviderModelError,
    ProviderRequestError,
    ProviderUnavailableError,
    StreamItem,
    TextDelta,
    ToolSpec,
)


class FakeProvider:
    name = "openai"

    def __init__(self, outcome: Exception | None = None) -> None:
        self.outcome = outcome

    def verify_credentials(self) -> None:
        if self.outcome is not None:
            raise self.outcome

    async def complete(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> ModelTurn:
        return ModelTurn(text="ok")

    async def stream(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> AsyncIterator[StreamItem]:
        yield TextDelta("ok")
        yield ModelTurn(text="ok")


def test_fake_satisfies_protocol() -> None:
    assert isinstance(FakeProvider(), LLMProvider)


def test_success_returns_none() -> None:
    FakeProvider().verify_credentials()


def test_errors_are_provider_errors() -> None:
    assert issubclass(ProviderAuthError, ProviderError)
    assert issubclass(ProviderUnavailableError, ProviderError)
    assert issubclass(ProviderRequestError, ProviderError)
    assert issubclass(ProviderModelError, ProviderError)


def test_auth_error_carries_provider_without_secret() -> None:
    err = ProviderAuthError("openai")
    assert err.provider == "openai"
    assert "openai" in str(err)


def test_unavailable_error_reports_attempts() -> None:
    err = ProviderUnavailableError("anthropic", attempts=3)
    assert err.attempts == 3
    with pytest.raises(ProviderUnavailableError):
        FakeProvider(err).verify_credentials()
