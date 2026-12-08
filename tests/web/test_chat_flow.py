"""User Story 2: a signed-in person chats with Patu, who looks things up with read-only tools."""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path

import anyio
import httpx2 as httpx
import pytest

from entrepataseturnos_agent.llm.port import ExchangeItem, ModelTurn, ToolSpec, Turn
from tests.contract.mcp_stub import STUB_INSTRUCTIONS, StubMcp
from tests.fakes import FakeModel, text, tool, tool_rounds
from tests.support import sign
from tests.web.conftest import bearer, events, make_harness

pytestmark = pytest.mark.anyio

FREE_DATES = {"start": "2027-01-01", "end": "2027-01-31"}


def free_dates_then_answer(
    system: str, exchange: Sequence[ExchangeItem], tools: Sequence[ToolSpec]
) -> ModelTurn:
    if not tool_rounds(exchange):
        return tool("stays_free_dates", FREE_DATES)
    return text("Temos vagas em 05/01/2027 e 06/01/2027.")


async def test_chat_with_one_tool_call(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    model = FakeModel(respond=free_dates_then_answer)
    harness = make_harness(mcp_stub, model, tmp_path)
    token = sign(sub="42")
    async with harness.client() as client:
        resp = await client.post(
            "/api/chat",
            json={"message": "Tem vaga em janeiro?"},
            headers=bearer(token),
        )
    await harness.mcp.aclose()

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reply"] == {"role": "assistant", "text": "Temos vagas em 05/01/2027 e 06/01/2027."}
    assert body["finish"] == "complete"
    assert body["correlation_id"] == resp.headers["x-correlation-id"]

    # The model got the policy + Patu's instructions and the read-only tools.
    first = model.calls[0]
    assert STUB_INSTRUCTIONS in first.system
    assert "stays_free_dates" in first.tools and "stays_cancel" not in first.tools
    # The tool really ran on the MCP server, as the person.
    assert len(mcp_stub.calls) == 1
    call = mcp_stub.calls[0]
    assert (call.name, call.arguments, call.meta_token) == ("stays_free_dates", FREE_DATES, token)
    assert call.correlation_id == body["correlation_id"]
    # The second model call saw the fenced result.
    second_round = tool_rounds(model.calls[1].exchange)[0]
    assert second_round.results[0].content.startswith(
        '<tool_result name="stays_free_dates" status="ok">'
    )
    assert "2027-01-05" in second_round.results[0].content

    audit_models = events(logs, "audit.model_call")
    audit_tools = events(logs, "audit.tool_call")
    assert len(audit_models) == 2 and len(audit_tools) == 1
    for record in audit_models + audit_tools:
        assert record["correlation_id"] == body["correlation_id"]
    assert audit_tools[0]["tool"] == "stays_free_dates" and audit_tools[0]["outcome"] == "ok"
    assert audit_models[0]["model"] == "decoy-model-1" and audit_models[0]["outcome"] == "ok"
    done = events(logs, "chat.completed")
    assert len(done) == 1
    assert done[0]["finish"] == "complete" and done[0]["status"] == 200
    assert (done[0]["model_calls"], done[0]["tool_calls"]) == (2, 1)
    assert len(done[0]["user"]) == 16 and done[0]["user"] != "42"


async def test_history_reaches_the_model_in_order(mcp_stub: StubMcp, tmp_path: Path) -> None:
    model = FakeModel(script=[text("Claro!")])
    harness = make_harness(mcp_stub, model, tmp_path)
    history = [
        {"role": "user", "text": "Oi"},
        {"role": "assistant", "text": "Olá! Sou o Patu."},
        {"role": "user", "text": "Tenho um cachorro."},
    ]
    async with harness.client() as client:
        resp = await client.post(
            "/api/chat", json={"message": "Pode me ajudar?", "history": history}, headers=bearer()
        )
    await harness.mcp.aclose()
    assert resp.status_code == 200
    assert model.calls[0].exchange == [
        Turn("user", "Oi"),
        Turn("assistant", "Olá! Sou o Patu."),
        Turn("user", "Tenho um cachorro."),
        Turn("user", "Pode me ajudar?"),
    ]
    assert mcp_stub.calls == []  # no tool needed, no tool called


async def test_concurrent_requests_keep_their_own_tokens(mcp_stub: StubMcp, tmp_path: Path) -> None:
    mcp_stub.tool_delay = 0.2

    async def slow(
        system: str, exchange: Sequence[ExchangeItem], tools: Sequence[ToolSpec]
    ) -> ModelTurn:
        await anyio.sleep(0.05)
        return free_dates_then_answer(system, exchange, tools)

    harness = make_harness(mcp_stub, FakeModel(respond=slow), tmp_path)
    tokens = {sign(sub=str(i)) for i in range(4)}
    replies: dict[str, httpx.Response] = {}

    async with harness.client() as client:

        async def one(token: str) -> None:
            replies[token] = await client.post(
                "/api/chat", json={"message": "Vagas?"}, headers=bearer(token)
            )

        async with anyio.create_task_group() as tg:
            for token in tokens:
                tg.start_soon(one, token)
    await harness.mcp.aclose()

    assert all(r.status_code == 200 for r in replies.values())
    assert {c.meta_token for c in mcp_stub.calls} == tokens
    by_correlation = {r.json()["correlation_id"]: t for t, r in replies.items()}
    for call in mcp_stub.calls:
        assert by_correlation[call.correlation_id or ""] == call.meta_token


async def test_body_over_64_kib_is_413(mcp_stub: StubMcp, tmp_path: Path) -> None:
    model = FakeModel()
    harness = make_harness(mcp_stub, model, tmp_path)
    async with harness.client() as client:
        resp = await client.post(
            "/api/chat",
            content=b'{"message": "' + b"x" * (64 * 1024) + b'"}',
            headers={**bearer(), "Content-Type": "application/json"},
        )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "payload_too_large"
    assert model.calls == []


@pytest.mark.parametrize(
    "content,content_type",
    [
        (b"{not json", "application/json"),
        (b'{"message": ""}', "application/json"),
        (b'{"message": "oi", "history": [{"role": "system", "text": "x"}]}', "application/json"),
        (b'{"message": "oi"}', "text/plain"),
        (b"[]", "application/json"),
    ],
    ids=["not-json", "empty-message", "system-turn", "wrong-content-type", "array"],
)
async def test_invalid_body_is_400_without_model_call(
    mcp_stub: StubMcp, tmp_path: Path, content: bytes, content_type: str
) -> None:
    model = FakeModel()
    harness = make_harness(mcp_stub, model, tmp_path)
    async with harness.client() as client:
        resp = await client.post(
            "/api/chat", content=content, headers={**bearer(), "Content-Type": content_type}
        )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"
    assert model.calls == [] and mcp_stub.http == []
