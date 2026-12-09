"""Streaming contract, identical for both adapters (spec 004 research R2, constitution V)."""

from __future__ import annotations

import json
from typing import Any

import httpx2 as httpx
import pytest

from entrepataseturnos_agent.llm.port import (
    LLMProvider,
    ModelTurn,
    ProviderAuthError,
    ProviderUnavailableError,
    StreamItem,
    TextDelta,
    Turn,
)

from .adapter_harness import Recorder, Stream, sse
from .test_adapters_tools import ADAPTERS, CALLER_TOKEN, TOOLS, Factory

pytestmark = pytest.mark.anyio


async def collect(provider: LLMProvider) -> list[StreamItem]:
    items: list[StreamItem] = []
    async for item in provider.stream(
        "SYSTEM POLICY", [Turn("user", "Oi")], TOOLS, max_output_tokens=256, timeout=30
    ):
        items.append(item)
    return items


def split(items: list[StreamItem]) -> tuple[list[str], ModelTurn]:
    deltas = [i.text for i in items[:-1] if isinstance(i, TextDelta)]
    assert len(deltas) == len(items) - 1, "only TextDelta items before the final turn"
    final = items[-1]
    assert isinstance(final, ModelTurn), "the last item is the final ModelTurn"
    return deltas, final


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_text_streams_as_deltas_then_one_final_turn(factory: Factory, name: str) -> None:
    rec = Recorder(Stream(sse(f"{name}_stream_text.sse")))
    deltas, final = split(await collect(factory(rec, [])))
    assert deltas == ["Olá! ", "Como posso ajudar?"]
    assert final.text == "".join(deltas) == "Olá! Como posso ajudar?"
    assert final.tool_calls == ()
    assert final.stop == "end"
    assert (final.usage.input_tokens, final.usage.output_tokens) == (812, 9)
    body = rec.json_body()
    assert body["stream"] is True
    assert "SYSTEM POLICY" in json.dumps(body)


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_text_then_tool_calls_are_assembled(factory: Factory, name: str) -> None:
    rec = Recorder(Stream(sse(f"{name}_stream_tools.sse")))
    deltas, final = split(await collect(factory(rec, [])))
    assert "".join(deltas) == final.text == "Vou verificar."
    assert final.stop == "tool_use"
    assert [c.name for c in final.tool_calls] == ["stays_check_in_times", "profile_me"]
    assert final.tool_calls[0].arguments == {"date": "2027-01-05"}
    assert final.tool_calls[1].arguments == {}
    assert all(c.id for c in final.tool_calls)


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_invalid_streamed_arguments_become_none(factory: Factory, name: str) -> None:
    rec = Recorder(Stream(sse(f"{name}_stream_bad_args.sse")))
    deltas, final = split(await collect(factory(rec, [])))
    assert deltas == []
    assert final.tool_calls[0].name == "stays_free_dates"
    assert final.tool_calls[0].arguments is None


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_auth_failure_is_never_retried(factory: Factory, name: str) -> None:
    rec = Recorder(401)
    sleeps: list[float] = []
    with pytest.raises(ProviderAuthError):
        await collect(factory(rec, sleeps))
    assert len(rec.requests) == 1 and sleeps == []


@pytest.mark.parametrize("factory,name", ADAPTERS)
@pytest.mark.parametrize("status", [429, 503])
async def test_transient_failure_before_first_item_is_retried_twice(
    factory: Factory, name: str, status: int
) -> None:
    rec = Recorder(status, status, status)
    sleeps: list[float] = []
    with pytest.raises(ProviderUnavailableError):
        await collect(factory(rec, sleeps))
    assert len(rec.requests) == 3 and len(sleeps) == 2


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_retry_then_success(factory: Factory, name: str) -> None:
    rec = Recorder(503, Stream(sse(f"{name}_stream_text.sse")))
    deltas, final = split(await collect(factory(rec, [])))
    assert final.text == "Olá! Como posso ajudar?"
    assert len(rec.requests) == 2


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_failure_after_a_delta_is_not_retried(factory: Factory, name: str) -> None:
    # Events: [start, first text delta, ...]: break the connection after the first delta.
    fail_after = 2 if name == "openai" else 3
    rec = Recorder(Stream(sse(f"{name}_stream_text.sse"), fail_after=fail_after))
    received: list[Any] = []
    with pytest.raises(ProviderUnavailableError):
        async for item in factory(rec, []).stream(
            "S", [Turn("user", "Oi")], TOOLS, max_output_tokens=256, timeout=30
        ):
            received.append(item)
    assert received == [TextDelta("Olá! ")]
    assert len(rec.requests) == 1


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_network_error_before_any_item_is_retried(factory: Factory, name: str) -> None:
    rec = Recorder(httpx.ConnectError("down"), Stream(sse(f"{name}_stream_text.sse")))
    deltas, _ = split(await collect(factory(rec, [])))
    assert deltas
    assert len(rec.requests) == 2


@pytest.mark.parametrize("factory,name", ADAPTERS)
async def test_caller_token_never_reaches_the_provider(factory: Factory, name: str) -> None:
    rec = Recorder(Stream(sse(f"{name}_stream_text.sse")))
    await collect(factory(rec, []))
    assert CALLER_TOKEN not in rec.requests[0].content.decode()
