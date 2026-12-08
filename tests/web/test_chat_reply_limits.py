"""User Story 3: one JSON reply within the limits, ready to become streamable (research R10)."""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path

import anyio
import pytest

from entrepataseturnos_agent.chat.service import APOLOGY
from entrepataseturnos_agent.llm.port import (
    ExchangeItem,
    ModelTurn,
    ProviderUnavailableError,
    ToolSpec,
)
from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel, text, tool
from tests.web.conftest import bearer, make_harness

pytestmark = pytest.mark.anyio


async def test_deadline_gives_503_timeout_and_stops_work(mcp_stub: StubMcp, tmp_path: Path) -> None:
    async def stuck(*_: object) -> ModelTurn:
        await anyio.sleep(30)
        return text("too late")

    model = FakeModel(respond=stuck)
    harness = make_harness(mcp_stub, model, tmp_path, request_deadline_seconds=1.0)
    started = time.monotonic()
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
    await harness.mcp.aclose()
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "timeout"
    assert time.monotonic() - started < 2.0
    assert len(model.calls) == 1 and model.calls[0].timeout <= 1.0
    assert mcp_stub.calls == []


def always_a_tool(
    system: str, exchange: Sequence[ExchangeItem], tools: Sequence[ToolSpec]
) -> ModelTurn:
    if tools:
        return tool("profile_me")
    return text("Consegui ver parte das informações.")


async def test_tool_budget_then_one_last_answer_without_tools(
    mcp_stub: StubMcp, tmp_path: Path
) -> None:
    model = FakeModel(respond=always_a_tool)
    harness = make_harness(mcp_stub, model, tmp_path, max_tool_calls=3)
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
    await harness.mcp.aclose()
    assert resp.status_code == 200
    body = resp.json()
    assert body["finish"] == "limit"
    assert body["reply"]["text"] == "Consegui ver parte das informações."
    assert len(mcp_stub.calls) == 3
    assert len(model.calls) == 4
    assert all(call.tools for call in model.calls[:3])
    assert model.calls[3].tools == []


async def test_last_answer_failing_gives_the_apology(mcp_stub: StubMcp, tmp_path: Path) -> None:
    def tool_or_fail(
        system: str, exchange: Sequence[ExchangeItem], tools: Sequence[ToolSpec]
    ) -> ModelTurn:
        if tools:
            return tool("profile_me")
        raise ProviderUnavailableError("openai", 3)

    harness = make_harness(mcp_stub, FakeModel(respond=tool_or_fail), tmp_path, max_tool_calls=1)
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
    await harness.mcp.aclose()
    assert resp.status_code == 200
    assert resp.json()["finish"] == "limit"
    assert resp.json()["reply"]["text"] == APOLOGY


async def test_calls_get_at_most_their_timeout_and_the_time_left(
    mcp_stub: StubMcp, tmp_path: Path
) -> None:
    model = FakeModel(script=[tool("profile_me"), text("ok")])
    harness = make_harness(
        mcp_stub, model, tmp_path, model_timeout_seconds=7.0, request_deadline_seconds=5.0
    )
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
    await harness.mcp.aclose()
    assert resp.status_code == 200
    assert all(call.timeout <= 5.0 for call in model.calls)
    assert model.calls[1].timeout < model.calls[0].timeout

    model = FakeModel(script=[text("ok")])
    harness = make_harness(mcp_stub, model, tmp_path, model_timeout_seconds=7.0)
    async with harness.client() as client:
        await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
    await harness.mcp.aclose()
    assert model.calls[0].timeout == 7.0


# --- content negotiation (contracts/chat-api.md step 2) -----------------------------------------


@pytest.mark.parametrize(
    "accept",
    [
        None,
        "*/*",
        "application/*",
        "application/json",
        "text/event-stream, application/json;q=0.5",
        "text/html",
    ],
)
async def test_json_reply_when_json_is_acceptable(
    mcp_stub: StubMcp, tmp_path: Path, accept: str | None
) -> None:
    harness = make_harness(mcp_stub, FakeModel(script=[text("Olá")]), tmp_path)
    headers = bearer() | ({"Accept": accept} if accept is not None else {})
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={"message": "oi"}, headers=headers)
    await harness.mcp.aclose()
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")


@pytest.mark.parametrize(
    "accept", ["text/event-stream", "text/event-stream;q=1", "text/event-stream, */*;q=0"]
)
async def test_event_stream_only_is_406(mcp_stub: StubMcp, tmp_path: Path, accept: str) -> None:
    model = FakeModel()
    harness = make_harness(mcp_stub, model, tmp_path)
    async with harness.client() as client:
        resp = await client.post(
            "/api/chat", json={"message": "oi"}, headers=bearer() | {"Accept": accept}
        )
    assert resp.status_code == 406
    assert resp.json()["error"]["code"] == "not_acceptable"
    assert model.calls == []


async def test_negotiation_happens_after_auth(mcp_stub: StubMcp, tmp_path: Path) -> None:
    harness = make_harness(mcp_stub, FakeModel(), tmp_path)
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={}, headers={"Accept": "text/event-stream"})
    assert resp.status_code == 401
