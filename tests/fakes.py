"""A scripted core: stands in for the agent you are building, to test everything around it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import anyio

from entrepataseturnos_agent.chat.port import ChatOutcome, ChatStats, ReplySink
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
