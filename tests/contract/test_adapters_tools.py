"""Tool-calling contract, identical for both adapters (constitution Principle V, research R5)."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2 as httpx
import pytest
from pydantic import SecretStr

from entrepataseturnos_agent.llm.anthropic_adapter import AnthropicProvider
from entrepataseturnos_agent.llm.openai_adapter import OpenAIProvider
from entrepataseturnos_agent.llm.port import (
    LLMProvider,
    ModelTurn,
    ProviderAuthError,
    ProviderRequestError,
    ProviderUnavailableError,
    ToolCall,
    ToolResult,
    ToolRound,
    ToolSpec,
    Turn,
)
from tests.support import sign

from .adapter_harness import MODEL, Recorder, fixture

pytestmark = pytest.mark.anyio

DECOY_KEY = "sk-decoy-contract-0000000000"  # noqa: S105 - decoy test value
# A real-looking caller token, signed at test time (no token literal in the repository).
CALLER_TOKEN = sign(sub="42")
TOOLS = [
    ToolSpec(
        "stays_free_dates",
        "Free dates for a stay.",
        {"type": "object", "properties": {"start": {"type": "string"}}},
    )
]
Factory = Callable[[Recorder, list[float]], LLMProvider]


def make_openai(rec: Recorder, sleeps: list[float]) -> LLMProvider:
    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    return OpenAIProvider(
        SecretStr(DECOY_KEY), model=MODEL, async_http_client=rec.async_client(), async_sleep=sleep
    )


def make_anthropic(rec: Recorder, sleeps: list[float]) -> LLMProvider:
    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    return AnthropicProvider(
        SecretStr(DECOY_KEY), model=MODEL, async_http_client=rec.async_client(), async_sleep=sleep
    )


ADAPTERS = [
    pytest.param(make_openai, "openai", id="openai"),
    pytest.param(make_anthropic, "anthropic", id="anthropic"),
]


def complete(provider: LLMProvider, exchange: list[Any] | None = None) -> Awaitable[ModelTurn]:
    return provider.complete(
        "SYSTEM POLICY",
        exchange or [Turn("user", "Oi")],
        TOOLS,
        max_output_tokens=256,
        timeout=30,
    )


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_plain_text(factory: Factory, name: str) -> None:
    rec = Recorder(fixture(f"{name}_text.json"))
    turn = await complete(factory(rec, []))
    assert turn.text == "Olá! Como posso ajudar?"
    assert turn.tool_calls == ()
    assert turn.stop == "end"
    assert (turn.usage.input_tokens, turn.usage.output_tokens) == (812, 9)
    body = rec.json_body()
    assert body["model"] == MODEL
    assert "SYSTEM POLICY" in json.dumps(body)


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_one_tool_call(factory: Factory, name: str) -> None:
    rec = Recorder(fixture(f"{name}_one_tool.json"))
    turn = await complete(factory(rec, []))
    assert turn.stop == "tool_use"
    assert len(turn.tool_calls) == 1
    call = turn.tool_calls[0]
    assert call.name == "stays_free_dates"
    assert call.arguments == {"start": "2027-01-01", "end": "2027-01-31"}
    assert call.id


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_two_tool_calls(factory: Factory, name: str) -> None:
    rec = Recorder(fixture(f"{name}_two_tools.json"))
    turn = await complete(factory(rec, []))
    assert [c.name for c in turn.tool_calls] == ["stays_check_in_times", "profile_me"]
    assert turn.tool_calls[1].arguments == {}
    assert turn.text == "Vou verificar."


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_invalid_json_arguments_become_none(factory: Factory, name: str) -> None:
    rec = Recorder(fixture(f"{name}_bad_args.json"))
    turn = await complete(factory(rec, []))
    assert turn.tool_calls[0].name == "pets_get"
    assert turn.tool_calls[0].arguments is None


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_tool_results_go_back_in_the_native_slot(factory: Factory, name: str) -> None:
    rec = Recorder(fixture(f"{name}_text.json"))
    call = ToolCall("id-1", "stays_free_dates", {"start": "2027-01-01"})
    exchange: list[Any] = [
        Turn("user", "Tem vaga em janeiro?"),
        ToolRound(
            ModelTurn(text=None, tool_calls=(call,), stop="tool_use"),
            (ToolResult("id-1", "stays_free_dates", "<tool_result>[]</tool_result>", True),),
        ),
    ]
    await complete(factory(rec, []), exchange)
    body = rec.json_body()
    if name == "openai":
        tool_msgs = [m for m in body["messages"] if m["role"] == "tool"]
        assert tool_msgs == [
            {"role": "tool", "tool_call_id": "id-1", "content": "<tool_result>[]</tool_result>"}
        ]
        assert body["messages"][-2]["tool_calls"][0]["function"]["name"] == "stays_free_dates"
        assert body["tools"][0]["function"]["name"] == "stays_free_dates"
        assert body["store"] is False
    else:
        last = body["messages"][-1]
        assert last["role"] == "user"
        assert last["content"][0]["type"] == "tool_result"
        assert last["content"][0]["tool_use_id"] == "id-1"
        assert last["content"][0]["is_error"] is True
        assert body["messages"][-2]["content"][0]["type"] == "tool_use"
        assert body["tools"][0]["name"] == "stays_free_dates"
        assert body["system"] == "SYSTEM POLICY"


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_no_tools_means_no_tools_field(factory: Factory, name: str) -> None:
    rec = Recorder(fixture(f"{name}_text.json"))
    await factory(rec, []).complete("S", [Turn("user", "oi")], [], max_output_tokens=64, timeout=30)
    assert "tools" not in rec.json_body()


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_auth_error_is_not_retried(factory: Factory, name: str) -> None:
    rec = Recorder(401)
    with pytest.raises(ProviderAuthError):
        await complete(factory(rec, []))
    assert len(rec.requests) == 1


@pytest.mark.parametrize("factory,name", ADAPTERS)
@pytest.mark.parametrize(
    "failure", [429, 500, 503, httpx.ConnectError("down")], ids=["429", "500", "503", "connect"]
)
async def test_transient_retried_twice(factory: Factory, name: str, failure: Any) -> None:
    rec = Recorder(failure)
    sleeps: list[float] = []
    with pytest.raises(ProviderUnavailableError) as exc:
        await complete(factory(rec, sleeps))
    assert exc.value.attempts == 3 and len(rec.requests) == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0]


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_recovers_after_one_transient(factory: Factory, name: str) -> None:
    rec = Recorder(503, fixture(f"{name}_text.json"))
    turn = await complete(factory(rec, []))
    assert turn.text and len(rec.requests) == 2


@pytest.mark.parametrize("factory,name", ADAPTERS)
@pytest.mark.parametrize("status", [400, 404, 413, 422])
async def test_other_4xx_is_request_error(factory: Factory, name: str, status: int) -> None:
    rec = Recorder(status)
    with pytest.raises(ProviderRequestError):
        await complete(factory(rec, []))
    assert len(rec.requests) == 1


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_request_never_carries_the_callers_token(factory: Factory, name: str) -> None:
    # The adapters never see CallerIdentity; this guards against the chat layer leaking it.
    rec = Recorder(fixture(f"{name}_text.json"))
    await complete(factory(rec, []))
    raw = rec.requests[0].content.decode() + str(rec.requests[0].headers)
    assert CALLER_TOKEN not in raw
    assert "br.com.entrepataseturnos/api-token" not in raw
