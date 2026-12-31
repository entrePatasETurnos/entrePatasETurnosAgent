"""A scripted core: stands in for the agent you are building, to test everything around it."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import anyio

from entrepataseturnos_agent.chat.port import ChatOutcome, ChatStats, ReplySink
from entrepataseturnos_agent.llm.port import (
    ExchangeItem,
    ModelTurn,
    StreamItem,
    ToolSpec,
    Turn,
)
from entrepataseturnos_agent.tools.registry import activity_for
from entrepataseturnos_agent.tools.toolbox import Toolbox
from entrepataseturnos_agent.web.auth import CallerIdentity
from entrepataseturnos_agent.web.schemas import ChatRequest


@dataclass
class FakeCore:
    """Optionally calls one tool, then streams ``reply`` (or raises/awaits what it gives)."""

    reply: str | Exception | Callable[[], Awaitable[str]] = "oi"
    tool: str | None = None
    arguments: Mapping[str, Any] = field(default_factory=dict)
    delta_size: int = 4
    delta_delay: float = 0.0
    calls: list[ChatRequest] = field(default_factory=list)
    tools: Toolbox | None = None  # set by the harness

    async def answer(
        self,
        request: ChatRequest,
        identity: CallerIdentity,
        stats: ChatStats,
        *,
        sink: ReplySink,
    ) -> ChatOutcome:
        self.calls.append(request)
        if self.tool is not None:
            assert self.tools is not None
            await sink.activity(*activity_for(self.tool))
            stats.tool_calls += 1
            await self.tools.call(self.tool, self.arguments, identity)
        if isinstance(self.reply, Exception):
            raise self.reply
        body = self.reply if isinstance(self.reply, str) else await self.reply()
        for start in range(0, len(body), self.delta_size):
            if self.delta_delay:
                await anyio.sleep(self.delta_delay)
            await sink.delta(body[start : start + self.delta_size])
        return ChatOutcome()


class FakeLLM:
    """A model that says which dog it was told about, or asks (or gives/raises ``results``)."""

    name = "openai"
    model = "test-model"

    def __init__(self, *results: ModelTurn | Exception) -> None:
        self.results = list(results)  # one per call; the last one repeats
        self.offered: list[tuple[str, ...]] = []
        self.calls: list[tuple[str, tuple[ExchangeItem, ...]]] = []

    async def complete(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> ModelTurn:
        self.calls.append((system, tuple(exchange)))
        self.offered.append(tuple(tool.name for tool in tools))
        if self.results:
            result = self.results.pop(0) if len(self.results) > 1 else self.results[0]
            if isinstance(result, Exception):
                raise result
            return result
        last = exchange[-1]
        assert isinstance(last, Turn)
        data = json.loads(last.text.removeprefix("<data>").partition("</data>")[0])
        if data["dog"]:
            return ModelTurn(text=f"Cachorro selecionado: {data['dog']}.")
        options = [f"{n}. {dog['name']}" for n, dog in enumerate(data["dogs"], start=1)]
        return ModelTurn(text="\n".join(["Para qual cachorro?", *options]))

    def stream(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> AsyncIterator[StreamItem]:
        raise NotImplementedError
