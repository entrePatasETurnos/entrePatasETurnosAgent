"""A scripted model provider for chat tests (no network)."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from entrepataseturnos_agent.llm.port import (
    ExchangeItem,
    ModelTurn,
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
