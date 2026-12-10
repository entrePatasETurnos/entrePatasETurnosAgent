import anyio

from entrepataseturnos_agent.chat.graph import build_graph
from entrepataseturnos_agent.chat.port import ChatOutcome


class ChatService:
    def __init__(self, tools, *, deadline_seconds):
        self._tools = tools
        self._deadline_seconds = deadline_seconds
        self._graph = build_graph()

    async def answer(self, request, identity, stats, *, sink):
        with anyio.fail_after(self._deadline_seconds):
            messages = [(turn.role, turn.text) for turn in request.history]
            messages.append(("user", request.message))
            result = await self._graph.ainvoke({"messages": messages})
            await sink.delta(result["messages"][-1].text)
            return ChatOutcome()