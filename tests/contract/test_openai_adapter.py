"""The OpenAI adapter against recorded-shape answers: never the real API."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx2 as httpx
import pytest
from pydantic import SecretStr

from entrepataseturnos_agent.llm.openai_adapter import OpenAIProvider
from entrepataseturnos_agent.llm.port import (
    LLMProvider,
    ModelTurn,
    ProviderAuthError,
    ProviderRequestError,
    ProviderUnavailableError,
    TextDelta,
    ToolCall,
    ToolSpec,
    Turn,
    Usage,
)

pytestmark = pytest.mark.anyio
KEY = "decoy-openai-key"
SPEC = ToolSpec("pets_get", "One pet", {"type": "object"})


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def provider(handler: Callable[[httpx.Request], httpx.Response]) -> OpenAIProvider:
    async def no_sleep(seconds: float) -> None: ...

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAIProvider(SecretStr(KEY), model="test-model", http_client=client, sleep=no_sleep)


def completion(message: dict[str, Any], finish: str = "stop") -> dict[str, Any]:
    return {
        "id": "c1",
        "object": "chat.completion",
        "created": 1,
        "model": "test-model",
        "choices": [
            {"index": 0, "finish_reason": finish, "message": {"role": "assistant", **message}}
        ],
        "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11},
    }


async def ask(llm: LLMProvider, tools: tuple[ToolSpec, ...] = ()) -> ModelTurn:
    return await llm.complete("rules", [Turn("user", "oi")], tools, max_output_tokens=50, timeout=5)


async def test_request_and_text_answer() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=completion({"content": "Olá!"}))

    assert await ask(provider(handler)) == ModelTurn(text="Olá!", usage=Usage(9, 2))
    assert str(seen[0].url) == "https://api.openai.com/v1/chat/completions"
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(seen[0].content) == {
        "model": "test-model",
        "messages": [{"role": "system", "content": "rules"}, {"role": "user", "content": "oi"}],
        "max_completion_tokens": 50,
        "reasoning_effort": "none",
        "store": False,
    }


@pytest.mark.parametrize(("raw", "expected"), [('{"id": 7}', {"id": 7}), ("not json", None)])
async def test_tool_call(raw: str, expected: dict[str, Any] | None) -> None:
    call = {"id": "t1", "type": "function", "function": {"name": "pets_get", "arguments": raw}}

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["tools"][0]["function"]["name"] == "pets_get"
        return httpx.Response(200, json=completion({"tool_calls": [call]}, "tool_calls"))

    turn = await ask(provider(handler), (SPEC,))
    assert turn.stop == "tool_use"
    assert turn.tool_calls == (ToolCall("t1", "pets_get", expected),)


async def test_stream() -> None:
    chunks: list[dict[str, Any]] = [
        {"choices": [{"index": 0, "delta": {"content": "O"}}]},
        {"choices": [{"index": 0, "delta": {"content": "lá"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}},
    ]
    base = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "test-model"}
    lines = [f"data: {json.dumps(base | chunk)}\n\n" for chunk in chunks]
    body = "".join([*lines, "data: [DONE]\n\n"])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    stream = provider(handler).stream(
        "rules", [Turn("user", "oi")], (), max_output_tokens=50, timeout=5
    )
    assert [item async for item in stream] == [
        TextDelta("O"),
        TextDelta("lá"),
        ModelTurn(text="Olá", usage=Usage(9, 2)),
    ]


@pytest.mark.parametrize(
    ("status", "error", "attempts"),
    [
        (401, ProviderAuthError, 1),
        (400, ProviderRequestError, 1),
        (404, ProviderRequestError, 1),
        (429, ProviderUnavailableError, 3),
        (500, ProviderUnavailableError, 3),
    ],
)
async def test_errors(status: int, error: type[Exception], attempts: int) -> None:
    count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        return httpx.Response(status, json={"error": {"message": f"bad key {KEY}"}})

    with pytest.raises(error) as exc:
        await ask(provider(handler))
    assert count == attempts
    assert KEY not in str(exc.value) and exc.value.__suppress_context__
