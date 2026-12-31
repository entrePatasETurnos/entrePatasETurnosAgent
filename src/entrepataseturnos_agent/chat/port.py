"""The contract between the WebSocket (``web/ws.py``) and the agent's core (``chat/service.py``).

The WebSocket calls ``ChatCore.answer`` once per message and turns what comes out into events:

* ``sink.delta(text)``          -> a ``delta`` event: one more piece of the answer
* ``sink.activity(kind, label)``-> an ``activity`` event ("Consultando os pets…")
* returning a ``ChatOutcome``   -> ``done``
* raising ``TimeoutError``      -> ``error: timeout``
* raising ``McpUnavailable`` or ``ProviderError`` -> ``error: unavailable``
* any other exception           -> ``error: internal`` (details only in the logs)
* the person pressing stop cancels the task: never swallow the cancellation
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from entrepataseturnos_agent.web.auth import CallerIdentity
from entrepataseturnos_agent.web.schemas import ChatRequest

Finish = Literal["complete", "limit"]


class ReplySink(Protocol):
    """Where the answer goes while it is being written."""

    async def delta(self, text: str) -> None: ...

    async def activity(self, kind: str, label: str) -> None: ...


@dataclass(frozen=True)
class ChatOutcome:
    finish: Finish = "complete"  # "limit": the agent gave up early (too many tool calls, ...)


@dataclass
class ChatStats:
    """Counters for the log line of one message. Count as you go."""

    model_calls: int = 0
    tool_calls: int = 0


class ChatCore(Protocol):
    async def answer(
        self,
        request: ChatRequest,
        identity: CallerIdentity,
        stats: ChatStats,
        *,
        sink: ReplySink,
    ) -> ChatOutcome: ...
