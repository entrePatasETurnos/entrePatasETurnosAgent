"""Provider-agnostic LLM port (constitution Principle V).

Business logic depends only on this module; provider SDKs are imported exclusively by
their adapters. Error messages never contain credential material.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

ProviderName = Literal["openai", "anthropic"]
Role = Literal["user", "assistant"]
StopReason = Literal["end", "tool_use", "max_tokens", "other"]


# --- conversation types (data-model.md §4) -----------------------------------------------------


@dataclass(frozen=True)
class Turn:
    """A plain text turn: the person's messages and Patu's earlier answers."""

    role: Role
    text: str


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: Mapping[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None  # None: the provider sent arguments that are not a JSON object


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str
    content: str  # already wrapped and capped by the chat layer
    is_error: bool = False


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class ModelTurn:
    text: str | None
    tool_calls: tuple[ToolCall, ...] = ()
    stop: StopReason = "end"
    usage: Usage = field(default_factory=Usage)


@dataclass(frozen=True)
class ToolRound:
    """A model turn that asked for tools, followed by the results of those calls."""

    model_turn: ModelTurn
    results: tuple[ToolResult, ...]


ExchangeItem = Turn | ToolRound


@dataclass(frozen=True)
class TextDelta:
    """A piece of the model's text, as it is written (spec 004 research R2)."""

    text: str


StreamItem = TextDelta | ModelTurn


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


class ProviderRequestError(ProviderError):
    """The provider refused this request (4xx other than auth or rate limit).

    For example: the context is too long.
    """

    def __init__(self, provider: str) -> None:
        super().__init__(provider, f"{provider} refused the request")


class ProviderModelError(ProviderError):
    """The configured model does not exist for these credentials."""

    def __init__(self, provider: str) -> None:
        super().__init__(provider, f"{provider} does not offer the configured model")


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def verify_credentials(self) -> None:
        """Make a lightweight authenticated call. Raise ProviderError subclasses on failure."""
        ...

    async def complete(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> ModelTurn:
        """One model call.

        Raises ProviderAuthError, ProviderUnavailableError or ProviderRequestError.
        """
        ...

    def stream(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> AsyncIterator[StreamItem]:
        """One streamed model call: ``TextDelta`` items, then exactly one final ``ModelTurn``.

        The final turn carries the whole text, the tool calls, the stop reason and the usage.
        Retries happen only before the first item. Raises the same errors as ``complete``.
        """
        ...
