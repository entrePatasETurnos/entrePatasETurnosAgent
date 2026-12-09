"""OpenAI adapter. The only module allowed to import the ``openai`` SDK.

Chat Completions with function tools (research R5): the provider keeps no conversation state.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any

import anyio
import httpx2 as httpx
import openai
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

_STOP: dict[str, StopReason] = {"stop": "end", "tool_calls": "tool_use", "length": "max_tokens"}


def _classify(exc: Exception) -> Outcome | None:
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return Outcome.AUTH
    if isinstance(exc, openai.APIConnectionError):  # includes APITimeoutError
        return Outcome.RETRY
    if isinstance(exc, openai.APIStatusError):
        return Outcome.RETRY if exc.status_code == 429 or exc.status_code >= 500 else Outcome.FAIL
    if isinstance(exc, openai.OpenAIError):
        return Outcome.FAIL
    return None


def _classify_verify(exc: Exception) -> Outcome | None:
    return None if isinstance(exc, openai.NotFoundError) else _classify(exc)


def _parse_arguments(raw: str | None) -> dict[str, Any] | None:
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def to_messages(system: str, exchange: Sequence[ExchangeItem]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for item in exchange:
        if isinstance(item, Turn):
            messages.append({"role": item.role, "content": item.text})
            continue
        messages.append(
            {
                "role": "assistant",
                "content": item.model_turn.text,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": json.dumps(call.arguments or {}, ensure_ascii=False),
                        },
                    }
                    for call in item.model_turn.tool_calls
                ],
            }
        )
        for result in item.results:
            messages.append(
                {"role": "tool", "tool_call_id": result.call_id, "content": result.content}
            )
    return messages


def to_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": dict(tool.input_schema),
            },
        }
        for tool in tools
    ]


class OpenAIProvider:
    name = "openai"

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
        self._client = openai.OpenAI(
            api_key=api_key.get_secret_value(),
            timeout=timeout,
            max_retries=0,
            http_client=http_client,
        )
        self._aclient = openai.AsyncOpenAI(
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
        except openai.NotFoundError:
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
            "messages": to_messages(system, exchange),
            "max_completion_tokens": max_output_tokens,
            "store": False,
        }
        if tools:
            kwargs["tools"] = to_tools(tools)

        async def call() -> Any:
            left = max(deadline - time.monotonic(), 0.001)
            return await self._aclient.chat.completions.create(**kwargs, timeout=left)

        response = await call_with_retries(
            self.name,
            call,
            _classify,
            max_retries=self._max_retries,
            backoff_base=self._backoff_base,
            deadline=deadline,
            sleep=self._async_sleep,
        )
        choice = response.choices[0]
        message = choice.message
        calls = tuple(
            ToolCall(
                id=tc.id, name=tc.function.name, arguments=_parse_arguments(tc.function.arguments)
            )
            for tc in (message.tool_calls or [])
            if getattr(tc, "type", "function") == "function"
        )
        usage = response.usage
        return ModelTurn(
            text=message.content or None,
            tool_calls=calls,
            stop=_STOP.get(choice.finish_reason or "", "other"),
            usage=Usage(
                input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(usage, "completion_tokens", 0) or 0,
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
        """Chat Completions with ``stream=True`` (spec 004 research R2)."""
        deadline = time.monotonic() + timeout
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": to_messages(system, exchange),
            "max_completion_tokens": max_output_tokens,
            "store": False,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            kwargs["tools"] = to_tools(tools)

        async def items() -> AsyncIterator[StreamItem]:
            left = max(deadline - time.monotonic(), 0.001)
            chunks = await self._aclient.chat.completions.create(**kwargs, timeout=left)
            texts: list[str] = []
            calls: dict[int, dict[str, Any]] = {}
            finish: str | None = None
            usage: Any = None
            try:
                async for chunk in chunks:
                    if getattr(chunk, "usage", None) is not None:
                        usage = chunk.usage
                    for choice in chunk.choices:
                        delta = choice.delta
                        if delta.content:
                            texts.append(delta.content)
                            yield TextDelta(delta.content)
                        for part in delta.tool_calls or []:
                            slot = calls.setdefault(part.index, {"id": "", "name": "", "args": []})
                            if part.id:
                                slot["id"] = part.id
                            function = part.function
                            if function is not None:
                                if function.name:
                                    slot["name"] = function.name
                                if function.arguments:
                                    slot["args"].append(function.arguments)
                        if choice.finish_reason:
                            finish = choice.finish_reason
            finally:
                await chunks.close()
            yield ModelTurn(
                text="".join(texts) or None,
                tool_calls=tuple(
                    ToolCall(
                        id=slot["id"],
                        name=slot["name"],
                        arguments=_parse_arguments("".join(slot["args"])),
                    )
                    for _, slot in sorted(calls.items())
                ),
                stop=_STOP.get(finish or "", "other"),
                usage=Usage(
                    input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                    output_tokens=getattr(usage, "completion_tokens", 0) or 0,
                ),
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
