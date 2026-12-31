from collections import OrderedDict

import anyio
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver

from entrepataseturnos_agent.chat.graph import Context, State, build_graph
from entrepataseturnos_agent.chat.port import ChatOutcome, ChatStats, ReplySink
from entrepataseturnos_agent.llm.port import LLMProvider
from entrepataseturnos_agent.tools.toolbox import Toolbox
from entrepataseturnos_agent.web.auth import CallerIdentity
from entrepataseturnos_agent.web.schemas import ChatRequest

MAX_SESSIONS = 1000


class ChatService:
    def __init__(
        self,
        tools: Toolbox,
        llm: LLMProvider,
        *,
        deadline_seconds: float,
        max_sessions: int = MAX_SESSIONS,
    ) -> None:
        self._tools = tools
        self._llm = llm
        self._deadline_seconds = deadline_seconds
        self._graph = build_graph()
        # Sessions live in this process: a restart forgets them (the history then fills the gap).
        self._saver = InMemorySaver()
        self._session_graph = build_graph(self._saver)
        self._max_sessions = max_sessions
        self._threads: OrderedDict[str, None] = OrderedDict()  # least recently used first

    async def answer(
        self,
        request: ChatRequest,
        identity: CallerIdentity,
        stats: ChatStats,
        *,
        sink: ReplySink,
    ) -> ChatOutcome:
        with anyio.fail_after(self._deadline_seconds):
            # The graph's State has graph_state: the user's text goes in, the reply comes out.
            # history: the earlier turns, for when the session is absent or forgotten.
            # A new Context per message: the identity valid right now, never shared between users.
            context = Context(
                tools=self._tools, identity=identity, llm=self._llm, stats=stats, sink=sink
            )
            message: State = {"graph_state": request.message, "history": request.history}
            if request.session_id is None:
                result = await self._graph.ainvoke(message, context=context)
            else:
                thread_id = await self._thread(identity, request.session_id)
                config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
                # "exit": save once, at the end, not after every node.
                result = await self._session_graph.ainvoke(
                    message, config, context=context, durability="exit"
                )
            await sink.delta(result["graph_state"])
            return ChatOutcome(finish=result.get("finish", "complete"))

    async def _thread(self, identity: CallerIdentity, session_id: str) -> str:
        """The LangGraph thread of this person's session. The verified subject is part of it, so
        knowing someone else's session ID opens nothing."""
        thread_id = f"{identity.subject}:{session_id}"
        self._threads[thread_id] = None
        self._threads.move_to_end(thread_id)
        while len(self._threads) > self._max_sessions:
            oldest, _ = self._threads.popitem(last=False)
            await self._saver.adelete_thread(oldest)
        return thread_id
