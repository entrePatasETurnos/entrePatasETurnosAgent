"""Contract for the LLMProvider port (data-model.md)."""

import pytest

from entrepataseturnos_agent.llm.port import (
    LLMProvider,
    ProviderAuthError,
    ProviderError,
    ProviderUnavailableError,
)


class FakeProvider:
    name = "openai"

    def __init__(self, outcome: Exception | None = None) -> None:
        self.outcome = outcome

    def verify_credentials(self) -> None:
        if self.outcome is not None:
            raise self.outcome


def test_fake_satisfies_protocol() -> None:
    assert isinstance(FakeProvider(), LLMProvider)


def test_success_returns_none() -> None:
    FakeProvider().verify_credentials()


def test_errors_are_provider_errors() -> None:
    assert issubclass(ProviderAuthError, ProviderError)
    assert issubclass(ProviderUnavailableError, ProviderError)


def test_auth_error_carries_provider_without_secret() -> None:
    err = ProviderAuthError("openai")
    assert err.provider == "openai"
    assert "openai" in str(err)


def test_unavailable_error_reports_attempts() -> None:
    err = ProviderUnavailableError("anthropic", attempts=3)
    assert err.attempts == 3
    with pytest.raises(ProviderUnavailableError):
        FakeProvider(err).verify_credentials()
