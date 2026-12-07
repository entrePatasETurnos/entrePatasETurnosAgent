"""Provider-agnostic LLM port (constitution Principle V).

Business logic depends only on this module; provider SDKs are imported exclusively by
their adapters. Error messages never contain credential material.
"""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

ProviderName = Literal["openai", "anthropic"]


class ProviderError(Exception):
    def __init__(self, provider: str, message: str) -> None:
        super().__init__(message)
        self.provider = provider


class ProviderAuthError(ProviderError):
    """The provider rejected the configured credentials."""

    def __init__(self, provider: str) -> None:
        super().__init__(provider, f"{provider} rejected the configured credentials")


class ProviderUnavailableError(ProviderError):
    """The provider could not be reached (timeout, network, 5xx) after retries."""

    def __init__(self, provider: str, attempts: int) -> None:
        super().__init__(provider, f"{provider} unavailable after {attempts} attempts")
        self.attempts = attempts


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def verify_credentials(self) -> None:
        """Make a lightweight authenticated call. Raise ProviderError subclasses on failure."""
        ...
