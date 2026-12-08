"""User Story 5: outages never leave a person hanging; /healthz is never affected (FR-023)."""

from __future__ import annotations

import io
import json
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

import anyio
import pytest

from entrepataseturnos_agent.chat.prompt import TOOLS_UNAVAILABLE
from entrepataseturnos_agent.llm.port import (
    ModelTurn,
    ProviderAuthError,
    ProviderRequestError,
    ProviderUnavailableError,
)
from tests.contract.mcp_stub import StubMcp, serve
from tests.fakes import FakeModel, text, tool
from tests.support import sign
from tests.web.conftest import bearer, events, make_harness

pytestmark = pytest.mark.anyio


async def test_mcp_down_when_a_tool_is_needed_is_503(tmp_path: Path, logs: io.StringIO) -> None:
    stub = StubMcp()
    model = FakeModel(script=[text("Olá"), tool("profile_me"), text("never")])
    with serve(stub):
        harness = make_harness(stub, model, tmp_path)
        async with harness.client() as client:
            warm = await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
    # the stub is stopped now; the catalog is still cached
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={"message": "perfil"}, headers=bearer())
        health = await client.get("/healthz")
    await harness.mcp.aclose()
    assert warm.status_code == 200
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "unavailable"
    assert resp.headers["retry-after"] == "30"
    assert health.status_code == 200
    failed = events(logs, "chat.failed")[-1]
    assert failed["error_code"] == "unavailable" and failed["status"] == 503
    assert events(logs, "audit.tool_call")[-1]["outcome"] == "unavailable"


async def test_mcp_never_reached_tells_patu_to_say_so(tmp_path: Path) -> None:
    stub = StubMcp(url="http://127.0.0.1:9/mcp")  # never served
    model = FakeModel(script=[text("O sistema está indisponível, tente mais tarde.")])
    harness = make_harness(stub, model, tmp_path)
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={"message": "Tem vaga?"}, headers=bearer())
    await harness.mcp.aclose()
    assert resp.status_code == 200
    assert model.calls[0].tools == []
    assert TOOLS_UNAVAILABLE in model.calls[0].system


@pytest.mark.parametrize(
    "error",
    [
        ProviderUnavailableError("openai", 3),
        ProviderRequestError("openai"),
        ProviderAuthError("openai"),
    ],
    ids=["unavailable", "request-error", "auth-error"],
)
async def test_provider_failures_are_503(
    mcp_stub: StubMcp, tmp_path: Path, error: Exception, logs: io.StringIO
) -> None:
    harness = make_harness(mcp_stub, FakeModel(script=[error]), tmp_path)
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
        health = await client.get("/healthz")
    await harness.mcp.aclose()
    assert resp.status_code == 503
    assert resp.json()["error"] == {
        "code": "unavailable",
        "message": "The assistant is temporarily unavailable. Try again later.",
    }
    assert health.status_code == 200
    assert "openai" not in resp.text  # no internals to the client


async def test_over_capacity_is_503_busy(mcp_stub: StubMcp, tmp_path: Path) -> None:
    release = anyio.Event()

    async def slow(*_: Any) -> ModelTurn:
        await release.wait()
        return text("ok")

    harness = make_harness(mcp_stub, FakeModel(respond=slow), tmp_path, max_concurrent_chats=1)
    results: list[int] = []
    async with harness.client() as client:

        async def first() -> None:
            results.append(
                (
                    await client.post("/api/chat", json={"message": "1"}, headers=bearer())
                ).status_code
            )

        async with anyio.create_task_group() as tg:
            tg.start_soon(first)
            while not harness.model.calls:
                await anyio.sleep(0.01)
            second = await client.post("/api/chat", json={"message": "2"}, headers=bearer())
            release.set()
    await harness.mcp.aclose()
    assert second.status_code == 503
    assert second.json()["error"]["code"] == "busy"
    assert second.headers["retry-after"] == "5"
    assert results == [200]


async def test_client_disconnect_cancels_the_conversation(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    cancelled = anyio.Event()
    started = anyio.Event()

    async def endless(*_: Any) -> ModelTurn:
        started.set()
        try:
            await anyio.sleep(30)
        except anyio.get_cancelled_exc_class():
            cancelled.set()
            raise
        return text("never")

    model = FakeModel(respond=endless)
    harness = make_harness(mcp_stub, model, tmp_path)
    body = json.dumps({"message": "oi"}).encode()
    gone = False
    sent: list[MutableMapping[str, Any]] = []

    async def receive() -> MutableMapping[str, Any]:
        nonlocal body
        if body:
            chunk, body = body, b""
            return {"type": "http.request", "body": chunk, "more_body": False}
        if gone:
            return {"type": "http.disconnect"}
        await anyio.sleep_forever()
        raise AssertionError  # pragma: no cover

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/chat",
        "raw_path": b"/api/chat",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"agent"),
            (b"content-type", b"application/json"),
            (b"authorization", f"Bearer {sign()}".encode()),
        ],
        "client": ("127.0.0.1", 5000),
        "server": ("agent", 80),
    }
    with anyio.fail_after(5):
        async with anyio.create_task_group() as tg:
            tg.start_soon(harness.app, scope, receive, send)
            await started.wait()
            gone = True
        await cancelled.wait()
    await harness.mcp.aclose()
    assert len(model.calls) == 1, "no further model calls after the client left"
    assert mcp_stub.calls == []
    assert events(logs, "chat.abandoned")
