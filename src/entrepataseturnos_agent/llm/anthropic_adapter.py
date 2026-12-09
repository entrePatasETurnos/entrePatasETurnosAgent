"""Anthropic (Claude) adapter. The only module allowed to import the ``anthropic`` SDK.

Messages API with ``tools`` / ``tool_use`` / ``tool_result`` blocks (research R5).
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any

import anthropic
import anyio
import httpx2 as httpx
from pydantic import SecretStr

from entrepataseturnos_agent.llm._retry import (
    Outcome,
    call_with_retries,
    stream_with_retries,
    verify_with_retries,
)
from entrepataseturnos_agent.llm.port import (
    ExchangeItem,
    ModelTurn,
    ProviderModelError,
    StopReason,
    StreamItem,
    TextDelta,
    ToolCall,
    ToolSpec,
    Turn,
    Usage,
)

_STOP: dict[str, StopReason] = {
    "end_turn": "end",
    "stop_sequence": "end",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
}


def _classify(exc: Exception) -> Outcome | None:
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return Outcome.AUTH
    if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
        return Outcome.RETRY
    if isinstance(exc, anthropic.APIStatusError):
        return Outcome.RETRY if exc.status_code == 429 or exc.status_code >= 500 else Outcome.FAIL
    if isinstance(exc, anthropic.AnthropicError):
        return Outcome.FAIL
    return None


def _classify_verify(exc: Exception) -> Outcome | None:
    return None if isinstance(exc, anthropic.NotFoundError) else _classify(exc)


def _append(messages: list[dict[str, Any]], role: str, blocks: list[dict[str, Any]]) -> None:
    # Consecutive turns of one role (e.g. two user messages in history) become one message.
    if messages and messages[-1]["role"] == role:
        messages[-1]["content"].extend(blocks)
    else:
        messages.append({"role": role, "content": blocks})


def to_messages(exchange: Sequence[ExchangeItem]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for item in exchange:
        if isinstance(item, Turn):
            _append(messages, item.role, [{"type": "text", "text": item.text}])
            continue
        blocks: list[dict[str, Any]] = []
        if item.model_turn.text:
            blocks.append({"type": "text", "text": item.model_turn.text})
        blocks.extend(
            {"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments or {}}
            for call in item.model_turn.tool_calls
        )
        _append(messages, "assistant", blocks)
        _append(
            messages,
            "user",
            [
                {
                    "type": "tool_result",
                    "tool_use_id": result.call_id,
                    "content": result.content,
                    "is_error": result.is_error,
                }
                for result in item.results
            ],
        )
    return messages


def to_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {"name": t.name, "description": t.description, "input_schema": dict(t.input_schema)}
        for t in tools
    ]


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        api_key: SecretStr,
        *,
        model: str,
        timeout: float = 10.0,
        max_retries: int = 2,
        backoff_base: float = 0.5,
        http_client: httpx.Client | None = None,
        async_http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], object] = time.sleep,
        async_sleep: Callable[[float], Awaitable[object]] = anyio.sleep,
    ) -> None:
        self.model = model
        self.timeout = timeout
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._sleep = sleep
        self._async_sleep = async_sleep
        # SDK retries are disabled: retry policy is explicit and shared across providers.
        self._client = anthropic.Anthropic(
            api_key=api_key.get_secret_value(),
            timeout=timeout,
            max_retries=0,
            http_client=http_client,
        )
        self._aclient = anthropic.AsyncAnthropic(
            api_key=api_key.get_secret_value(),
            max_retries=0,
            http_client=async_http_client,
        )

    def verify_credentials(self) -> None:
        try:
            verify_with_retries(
                self.name,
                lambda: self._client.models.retrieve(self.model),
                _classify_verify,
                max_retries=self._max_retries,
                backoff_base=self._backoff_base,
                sleep=self._sleep,
            )
        except anthropic.NotFoundError:
            raise ProviderModelError(self.name) from None

    async def aclose(self) -> None:
        await self._aclient.close()

    async def complete(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> ModelTurn:
        deadline = time.monotonic() + timeout
        kwargs: dict[str, Any] = {
            "model": self.model,
            "system": system,
            "messages": to_messages(exchange),
            "max_tokens": max_output_tokens,
        }
        if tools:
            kwargs["tools"] = to_tools(tools)

        async def call() -> Any:
            left = max(deadline - time.monotonic(), 0.001)
            return await self._aclient.messages.create(**kwargs, timeout=left)

        response = await call_with_retries(
            self.name,
            call,
            _classify,
            max_retries=self._max_retries,
            backoff_base=self._backoff_base,
            deadline=deadline,
            sleep=self._async_sleep,
        )
        texts: list[str] = []
        calls: list[ToolCall] = []
        for block in response.content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "tool_use":
                args = block.input if isinstance(block.input, dict) else None
                calls.append(ToolCall(id=block.id, name=block.name, arguments=args))
        usage = response.usage
        return ModelTurn(
            text="".join(texts) or None,
            tool_calls=tuple(calls),
            stop=_STOP.get(response.stop_reason or "", "other"),
            usage=Usage(
                input_tokens=getattr(usage, "input_tokens", 0) or 0,
                output_tokens=getattr(usage, "output_tokens", 0) or 0,
            ),
        )

    def stream(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> AsyncIterator[StreamItem]:
        """Messages API with ``stream=True`` (spec 004 research R2)."""
        deadline = time.monotonic() + timeout
        kwargs: dict[str, Any] = {
            "model": self.model,
            "system": system,
            "messages": to_messages(exchange),
            "max_tokens": max_output_tokens,
            "stream": True,
        }
        if tools:
            kwargs["tools"] = to_tools(tools)

        async def items() -> AsyncIterator[StreamItem]:
            left = max(deadline - time.monotonic(), 0.001)
            events = await self._aclient.messages.create(**kwargs, timeout=left)
            texts: list[str] = []
            blocks: dict[int, dict[str, Any]] = {}
            stop: str | None = None
            input_tokens = output_tokens = 0
            try:
                async for event in events:
                    kind = event.type
                    if kind == "message_start":
                        usage = event.message.usage
                        input_tokens = getattr(usage, "input_tokens", 0) or 0
                        output_tokens = getattr(usage, "output_tokens", 0) or 0
                    elif kind == "content_block_start":
                        block = event.content_block
                        if block.type == "tool_use":
                            blocks[event.index] = {"id": block.id, "name": block.name, "json": []}
                    elif kind == "content_block_delta":
                        delta = event.delta
                        if delta.type == "text_delta" and delta.text:
                            texts.append(delta.text)
                            yield TextDelta(delta.text)
                        elif delta.type == "input_json_delta" and event.index in blocks:
                            blocks[event.index]["json"].append(delta.partial_json)
                    elif kind == "message_delta":
                        stop = event.delta.stop_reason or stop
                        output_tokens = getattr(event.usage, "output_tokens", 0) or output_tokens
            finally:
                await events.close()
            yield ModelTurn(
                text="".join(texts) or None,
                tool_calls=tuple(
                    ToolCall(id=b["id"], name=b["name"], arguments=_parse_input("".join(b["json"])))
                    for _, b in sorted(blocks.items())
                ),
                stop=_STOP.get(stop or "", "other"),
                usage=Usage(input_tokens=input_tokens, output_tokens=output_tokens),
            )

        return stream_with_retries(
            self.name,
            items,
            _classify,
            max_retries=self._max_retries,
            backoff_base=self._backoff_base,
            deadline=deadline,
            sleep=self._async_sleep,
        )


def _parse_input(raw: str) -> dict[str, Any] | None:
    """Streamed tool input arrives as JSON text; an empty input is ``{}``."""
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
