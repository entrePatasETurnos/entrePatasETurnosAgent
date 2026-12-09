"""A scripted model provider for chat tests (no network)."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import anyio

from entrepataseturnos_agent.llm.port import (
    ExchangeItem,
    ModelTurn,
    ProviderUnavailableError,
    StreamItem,
    TextDelta,
    ToolCall,
    ToolRound,
    ToolSpec,
    Turn,
)

Respond = Callable[
    [str, Sequence[ExchangeItem], Sequence[ToolSpec]], "ModelTurn | Awaitable[ModelTurn]"
]


@dataclass
class ModelCall:
    system: str
    exchange: list[ExchangeItem]
    tools: list[str]
    timeout: float
    max_output_tokens: int


def text(value: str) -> ModelTurn:
    return ModelTurn(text=value, stop="end")


def tool(name: str, arguments: dict[str, Any] | None = None, call_id: str = "c1") -> ModelTurn:
    return ModelTurn(
        text=None,
        tool_calls=(ToolCall(call_id, name, {} if arguments is None else arguments),),
        stop="tool_use",
    )


def last_user_text(exchange: Sequence[ExchangeItem]) -> str:
    for item in reversed(exchange):
        if isinstance(item, Turn) and item.role == "user":
            return item.text
    return ""


def tool_rounds(exchange: Sequence[ExchangeItem]) -> list[ToolRound]:
    return [item for item in exchange if isinstance(item, ToolRound)]


@dataclass
class FakeModel:
    """Answers with ``respond(system, exchange, tools)``, or pops ``script`` items in order.

    A script item may be a ``ModelTurn``, an exception to raise, or a callable like ``respond``.
    """

    respond: Respond | None = None
    script: list[Any] = field(default_factory=list)
    name: str = "openai"
    calls: list[ModelCall] = field(default_factory=list)
    # stream(): the turn's text is sent in pieces of this many characters, each after a delay
    delta_size: int = 4
    delta_delay: float = 0.0
    # stream(): raise ProviderUnavailableError after this many deltas (a broken connection)
    fail_after_deltas: int | None = None
    streamed: int = 0
    verified: int = 0

    def verify_credentials(self) -> None:
        self.verified += 1

    async def complete(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> ModelTurn:
        return await self._next(system, exchange, tools, max_output_tokens, timeout)

    async def stream(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> AsyncIterator[StreamItem]:
        self.streamed += 1
        turn = await self._next(system, exchange, tools, max_output_tokens, timeout)
        body = turn.text or ""
        for sent, start in enumerate(range(0, len(body), self.delta_size)):
            if self.fail_after_deltas is not None and sent >= self.fail_after_deltas:
                raise ProviderUnavailableError(self.name, 1)
            if self.delta_delay:
                await anyio.sleep(self.delta_delay)
            yield TextDelta(body[start : start + self.delta_size])
        yield turn

    async def _next(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        max_output_tokens: int,
        timeout: float,
    ) -> ModelTurn:
        self.calls.append(
            ModelCall(system, list(exchange), [t.name for t in tools], timeout, max_output_tokens)
        )
        step: Any = self.script.pop(0) if self.script else self.respond
        if step is None:
            raise AssertionError("FakeModel has nothing left to say")
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, ModelTurn):
            return step
        result = step(system, exchange, tools)
        if inspect.isawaitable(result):
            result = await result
        assert isinstance(result, ModelTurn)
        return result
