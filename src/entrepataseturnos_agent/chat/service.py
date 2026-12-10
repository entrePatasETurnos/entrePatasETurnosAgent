"""BLANK: the agent's core. This is the file you build.

Today it only proves that the connections work: it asks the MCP server which tools exist and
streams one fixed sentence back over the WebSocket. There is no model, prompt, memory or loop.

What an agent does here, one step at a time:

1. Call a model with ``request.message`` and stream its text with ``sink.delta``
   (adapter in ``llm/``, prompt in ``chat/prompt.py``).
2. Send ``request.history`` too, so it remembers the conversation.
3. Tell the model which tools exist: ``(await self._tools.available()).tools``.
4. THE LOOP: while the model asks for a tool, run it with ``self._tools.call(...)``, give the
   result back to the model, and call the model again. Put a limit on the number of rounds.
"""

from __future__ import annotations

import anyio

from entrepataseturnos_agent.chat.port import ChatOutcome, ChatStats, ReplySink
from entrepataseturnos_agent.tools.toolbox import Toolbox
from entrepataseturnos_agent.web.auth import CallerIdentity
from entrepataseturnos_agent.web.schemas import ChatRequest


class ChatService:
    def __init__(self, tools: Toolbox, *, deadline_seconds: float) -> None:
        self._tools = tools
        self._deadline = deadline_seconds

    async def answer(
        self,
        request: ChatRequest,
        identity: CallerIdentity,
        stats: ChatStats,
        *,
        sink: ReplySink,
    ) -> ChatOutcome:
        with anyio.fail_after(self._deadline):
            # TODO: your agent goes here. Replace everything below.
            catalog = await self._tools.available()
            await sink.delta("Olá! Meu cérebro ainda está em branco. ")
            if catalog.fetched:
                await sink.delta(f"MCP: conectado, {len(catalog.tools)} ferramentas.")
            else:
                await sink.delta("MCP: fora do ar.")
            return ChatOutcome()
