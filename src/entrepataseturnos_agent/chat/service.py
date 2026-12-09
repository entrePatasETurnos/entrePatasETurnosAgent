"""One chat request: model ⇄ read-only tool rounds under a budget and a deadline (research R10).

The service never sees the HTTP layer. With a ``ReplySink`` (the WebSocket, spec 004 research R3)
model calls are streamed: every piece of text goes to ``sink.delta`` as it is written, and
``sink.activity`` announces each tool call that is about to run. Without a sink (``POST``) the
behaviour is exactly 0.3.0's. It raises provider errors, ``McpUnavailable`` (and
subclasses) or ``TimeoutError`` (request deadline); the web layer turns them into ``503``.
Audit records carry names, outcomes, sizes and timings only — never text, arguments or tokens.
"""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Literal, Protocol

import anyio
from mcp.shared.exceptions import MCPError

from entrepataseturnos_agent.chat.prompt import system_prompt, wrap_tool_result
from entrepataseturnos_agent.llm.port import (
    ExchangeItem,
    LLMProvider,
    ModelTurn,
    ProviderAuthError,
    ProviderError,
    ProviderRequestError,
    ProviderUnavailableError,
    TextDelta,
    ToolCall,
    ToolResult,
    ToolRound,
    ToolSpec,
    Turn,
)
from entrepataseturnos_agent.log import get_logger
from entrepataseturnos_agent.tools.catalog import (
    CatalogEntry,
    ToolCatalog,
    render_result,
    validate_arguments,
)
from entrepataseturnos_agent.tools.client import (
    McpClient,
    McpSession,
    McpTimeout,
    McpUnauthorized,
    McpUnavailable,
)
from entrepataseturnos_agent.tools.registry import activity_for
from entrepataseturnos_agent.web.auth import CallerIdentity
from entrepataseturnos_agent.web.schemas import ChatRequest

Finish = Literal["complete", "limit"]

APOLOGY = (
    "Desculpe, não consegui concluir sua solicitação agora. "
    "Tente de novo em instantes ou acesse o site do entre Patas e Turnos."
)
NOT_EXECUTED = (
    "This tool call was not executed: the limit of tool calls for this message was reached."
)
UNKNOWN_TOOL = "This tool is not available in this chat."
BAD_ARGUMENTS = "The arguments are not valid for this tool: "
LIMIT_NOTE = (
    "You have used all the tool calls allowed for this message. "
    "Answer now with what you already know, and say briefly what you could not check."
)


TURN_SEPARATOR = "\n\n"  # between the texts of two model turns in a streamed answer


class ReplySink(Protocol):
    """Receives a reply as it is produced (spec 004). Must not raise for ordinary input."""

    async def delta(self, text: str) -> None: ...

    async def activity(self, kind: str, label: str) -> None: ...


class _Stream:
    """The streamed answer so far: every delta sent, with separators between model turns."""

    def __init__(self, sink: ReplySink) -> None:
        self.sink = sink
        self.parts: list[str] = []
        self._new_turn = False

    def next_turn(self) -> None:
        self._new_turn = bool(self.parts)

    async def send(self, text: str) -> None:
        if not text:
            return
        if self._new_turn:
            self._new_turn = False
            self.parts.append(TURN_SEPARATOR)
            await self.sink.delta(TURN_SEPARATOR)
        self.parts.append(text)
        await self.sink.delta(text)

    @property
    def text(self) -> str:
        return "".join(self.parts)


@dataclass(frozen=True)
class ChatLimitsConfig:
    max_tool_calls: int
    tool_timeout_seconds: float
    tool_result_max_bytes: int
    model_timeout_seconds: float
    request_deadline_seconds: float
    max_output_tokens: int


@dataclass(frozen=True)
class ChatOutcome:
    text: str
    finish: Finish
    model_calls: int
    tool_calls: int


@dataclass
class ChatStats:
    """Counters of one request, readable by the caller even when the request fails."""

    model_calls: int = 0
    tool_calls: int = 0
    finish: Finish | None = None


class _Budget:
    def __init__(
        self,
        cfg: ChatLimitsConfig,
        clock: Callable[[], float],
        stats: ChatStats,
        stream: _Stream | None = None,
    ) -> None:
        self._clock = clock
        self.stats = stats
        self.stream = stream
        self.deadline = clock() + cfg.request_deadline_seconds
        self.tool_calls_left = cfg.max_tool_calls
        self.model_calls_left = cfg.max_tool_calls + 1

    @property
    def model_calls(self) -> int:
        return self.stats.model_calls

    @property
    def tool_calls(self) -> int:
        return self.stats.tool_calls

    def time_left(self, cap: float) -> float:
        left = self.deadline - self._clock()
        if left <= 0:
            raise TimeoutError("request deadline reached")
        return min(cap, left)


_TOOL_NAME = re.compile(r"[A-Za-z0-9_\-]{1,64}")


def _loggable_name(name: str) -> str:
    """Tool names come from the model: log them only when they look like a tool name."""
    return name if _TOOL_NAME.fullmatch(name) else "(invalid)"


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class ChatService:
    def __init__(
        self,
        provider: LLMProvider,
        model: str,
        client: McpClient,
        catalog: ToolCatalog,
        cfg: ChatLimitsConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._provider = provider
        self._model = model
        self._client = client
        self._catalog = catalog
        self._cfg = cfg
        self._clock = clock

    async def answer(
        self,
        request: ChatRequest,
        identity: CallerIdentity,
        stats: ChatStats | None = None,
        *,
        sink: ReplySink | None = None,
    ) -> ChatOutcome:
        budget = _Budget(
            self._cfg,
            self._clock,
            stats if stats is not None else ChatStats(),
            _Stream(sink) if sink is not None else None,
        )
        with anyio.fail_after(self._cfg.request_deadline_seconds):
            async with AsyncExitStack() as stack:
                return await self._run(request, identity, budget, stack)

    async def _run(
        self,
        request: ChatRequest,
        identity: CallerIdentity,
        budget: _Budget,
        stack: AsyncExitStack,
    ) -> ChatOutcome:
        entry = await self._catalog.get(budget.time_left(self._cfg.tool_timeout_seconds))
        system = system_prompt(entry.instructions, tools_available=entry.fetched)
        exchange: list[ExchangeItem] = [Turn(t.role, t.text) for t in request.history]
        exchange.append(Turn("user", request.message))
        session: McpSession | None = None
        exhausted = False

        async def open_session() -> McpSession:
            nonlocal session
            if session is None:
                timeout = budget.time_left(self._cfg.tool_timeout_seconds)
                session = await stack.enter_async_context(self._client.session(timeout))
            return session

        while True:
            offered: Sequence[ToolSpec] = entry.tools if budget.tool_calls_left > 0 else ()
            if exhausted:
                return await self._last_answer(system, exchange, budget)
            if budget.model_calls_left <= 0:  # defensive: unreachable with the tool budget above
                return await self._last_answer(system, exchange, budget)
            turn = await self._model_call(system, exchange, offered, budget)
            if not turn.tool_calls or not offered:
                if not turn.text and budget.stream is not None:
                    await budget.stream.send(APOLOGY)
                return ChatOutcome(
                    text=self._answer_text(turn.text or APOLOGY, budget),
                    finish="complete" if turn.text else "limit",
                    model_calls=budget.model_calls,
                    tool_calls=budget.tool_calls,
                )
            results: list[ToolResult] = []
            for call in turn.tool_calls:
                if budget.tool_calls_left <= 0:
                    results.append(self._error_result(call, NOT_EXECUTED))
                    continue
                budget.tool_calls_left -= 1
                results.append(await self._tool_call(call, entry, open_session, identity, budget))
            exchange.append(ToolRound(turn, tuple(results)))
            exhausted = budget.tool_calls_left <= 0

    async def _last_answer(
        self, system: str, exchange: list[ExchangeItem], budget: _Budget
    ) -> ChatOutcome:
        """Budget spent: one call without tools for a best-effort answer, or a fixed apology."""
        exchange = [*exchange, Turn("user", LIMIT_NOTE)]
        try:
            turn = await self._model_call(system, exchange, (), budget)
            text = turn.text or APOLOGY
            failed = not turn.text
        except ProviderError:
            text = APOLOGY
            failed = True
        if failed and budget.stream is not None:
            budget.stream.next_turn()
            await budget.stream.send(APOLOGY)
        return ChatOutcome(
            text=self._answer_text(text, budget),
            finish="limit",
            model_calls=budget.model_calls,
            tool_calls=budget.tool_calls,
        )

    @staticmethod
    def _answer_text(last_turn_text: str, budget: _Budget) -> str:
        """POST: the last turn's text. Streamed: everything the person was sent (research R3)."""
        return budget.stream.text if budget.stream is not None else last_turn_text

    async def _model_call(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        budget: _Budget,
    ) -> ModelTurn:
        timeout = budget.time_left(self._cfg.model_timeout_seconds)
        budget.model_calls_left -= 1
        budget.stats.model_calls += 1
        started = time.monotonic()
        outcome = "ok"
        turn: ModelTurn | None = None
        try:
            with anyio.fail_after(timeout):
                if budget.stream is None:
                    turn = await self._provider.complete(
                        system,
                        exchange,
                        tools,
                        max_output_tokens=self._cfg.max_output_tokens,
                        timeout=timeout,
                    )
                else:
                    turn = await self._streamed_call(
                        system, exchange, tools, timeout, budget.stream
                    )
            return turn
        except TimeoutError:
            outcome = "timeout"
            raise ProviderUnavailableError(self._provider.name, 1) from None
        except ProviderAuthError:
            outcome = "auth_error"
            raise
        except ProviderRequestError:
            outcome = "request_error"
            raise
        except ProviderUnavailableError:
            outcome = "unavailable"
            raise
        finally:
            get_logger().info(
                "audit.model_call",
                extra={
                    "provider": self._provider.name,
                    "model": self._model,
                    "outcome": outcome if turn is not None or outcome != "ok" else "cancelled",
                    "latency_ms": _ms(started),
                    "input_tokens": turn.usage.input_tokens if turn else 0,
                    "output_tokens": turn.usage.output_tokens if turn else 0,
                },
            )

    async def _streamed_call(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        timeout: float,
        stream: _Stream,
    ) -> ModelTurn:
        stream.next_turn()
        final: ModelTurn | None = None
        items = self._provider.stream(
            system, exchange, tools, max_output_tokens=self._cfg.max_output_tokens, timeout=timeout
        )
        async for item in items:
            if isinstance(item, TextDelta):
                await stream.send(item.text)
            else:
                final = item
        if final is None:  # a provider stream must end with its final turn
            raise ProviderUnavailableError(self._provider.name, 1)
        return final

    @staticmethod
    def _error_result(call: ToolCall, message: str) -> ToolResult:
        return ToolResult(
            call_id=call.id,
            name=call.name,
            content=wrap_tool_result(call.name, "error", message),
            is_error=True,
        )

    async def _tool_call(
        self,
        call: ToolCall,
        entry: CatalogEntry,
        open_session: Callable[[], Awaitable[McpSession]],
        identity: CallerIdentity,
        budget: _Budget,
    ) -> ToolResult:
        started = time.monotonic()
        budget.stats.tool_calls += 1
        fields: dict[str, object] = {
            "server": self._client.server.name,
            "tool": _loggable_name(call.name),
            "result_bytes": 0,
            "truncated": False,
        }
        outcome = "ok"
        try:
            if call.name not in entry.names:
                outcome = "refused"
                return self._error_result(call, UNKNOWN_TOOL)
            problem = (
                "arguments must be a JSON object"
                if call.arguments is None
                else validate_arguments(entry, call.name, call.arguments)
            )
            if problem is not None or call.arguments is None:
                outcome = "invalid_arguments"
                return self._error_result(call, BAD_ARGUMENTS + (problem or "invalid"))
            if budget.stream is not None:
                await budget.stream.sink.activity(*activity_for(call.name))
            try:
                session = await open_session()
                timeout = budget.time_left(self._cfg.tool_timeout_seconds)
                result = await self._client.call_tool(
                    session, call.name, call.arguments, identity, timeout
                )
            except McpTimeout:
                outcome = "timeout"
                raise
            except McpUnauthorized:
                outcome = "unauthorized"
                raise
            except McpUnavailable:
                outcome = "unavailable"
                raise
            except MCPError as exc:
                outcome = "tool_error"
                return self._error_result(call, f"The tool failed: {exc.message}"[:300])
            except anyio.get_cancelled_exc_class():
                outcome = "cancelled"
                raise
            rendered = render_result(result, self._cfg.tool_result_max_bytes)
            fields["result_bytes"] = rendered.result_bytes
            fields["truncated"] = rendered.truncated
            status: Literal["ok", "error"] = "error" if result.is_error else "ok"
            if result.is_error:
                outcome = "tool_error"
            return ToolResult(
                call_id=call.id,
                name=call.name,
                content=wrap_tool_result(call.name, status, rendered.text),
                is_error=bool(result.is_error),
            )
        finally:
            get_logger().info(
                "audit.tool_call",
                extra={**fields, "outcome": outcome, "latency_ms": _ms(started)},
            )
