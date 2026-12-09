"""Spec 004 User Story 4: per-connection limits, outages and deadlines (T032)."""

from __future__ import annotations

import io
import time
from pathlib import Path

import anyio
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from entrepataseturnos_agent.llm.port import ModelTurn
from tests.contract.mcp_stub import StubMcp, serve
from tests.fakes import FakeModel, text, tool
from tests.web.conftest import events
from tests.web.ws_support import (
    FakeClock,
    auth,
    chat,
    collect_reply,
    connect,
    expect_close,
    make_ws_harness,
    recv,
    send,
)


def ok_model() -> FakeModel:
    return FakeModel(respond=lambda *_: text("oi"))


def test_message_rate_limit(mcp_stub: StubMcp, tmp_path: Path) -> None:
    clock = FakeClock()
    model = ok_model()
    harness = make_ws_harness(
        mcp_stub, model, tmp_path, ws={"messages_per_minute": 2, "clock": clock}
    )
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        for frame_id in ("m1", "m2"):
            chat(ws, frame_id, "oi")
            assert collect_reply(ws, frame_id)[-1]["type"] == "done"
            clock.advance(10)
        chat(ws, "m3", "oi")
        limited = recv(ws)
        assert limited["type"] == "error" and limited["id"] == "m3"
        assert limited["error"]["code"] == "rate_limited"
        assert limited["retry_after"] == 40  # m1 leaves the window 60 s after it was sent
        assert len(model.calls) == 2
        clock.advance(41)
        chat(ws, "m4", "oi")
        assert collect_reply(ws, "m4")[-1]["type"] == "done"


def test_invalid_frames_budget(mcp_stub: StubMcp, tmp_path: Path) -> None:
    harness = make_ws_harness(mcp_stub, ok_model(), tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        for _ in range(5):
            send(ws, {"type": "hello"})
            event = recv(ws)
            assert event["error"]["code"] == "invalid_request" and "id" not in event
        send(ws, {"type": "hello"})
        assert expect_close(ws, 1008) == []


def test_idle_connection_is_closed(mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO) -> None:
    clock = FakeClock()
    harness = make_ws_harness(
        mcp_stub, ok_model(), tmp_path, ws={"idle_timeout_seconds": 900, "clock": clock}
    )
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        clock.advance(600)
        chat(ws, "m1", "oi")
        collect_reply(ws, "m1")
        clock.advance(600)
        auth(ws)  # a token refresh is not activity of the person
        clock.advance(301)
        expect_close(ws, 4408)
    assert events(logs, "ws.closed")[0]["reason"] == "idle"


def test_connection_cap(mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO) -> None:
    harness = make_ws_harness(mcp_stub, ok_model(), tmp_path, ws={"max_connections": 1})
    with TestClient(harness.app) as client, connect(client) as first:
        auth(first)
        with connect(client) as second:
            busy = expect_close(second, 1013)
        assert busy == [
            {
                "type": "error",
                "error": {
                    "code": "busy",
                    "message": "Too many conversations right now. Try again shortly.",
                },
                "retry_after": 5,
            }
        ]
        chat(first, "m1", "oi")
        assert collect_reply(first, "m1")[-1]["type"] == "done"
    assert [r["reason"] for r in events(logs, "ws.refused")] == ["busy"]


def test_mcp_down_is_a_per_message_error(tmp_path: Path, logs: io.StringIO) -> None:
    stub = StubMcp()
    model = FakeModel(script=[text("Olá"), tool("profile_me"), text("ainda aqui")])
    with serve(stub):
        harness = make_ws_harness(stub, model, tmp_path)
        client = TestClient(harness.app)
        client.__enter__()
        ws_cm = connect(client)
        ws = ws_cm.__enter__()
        auth(ws)
        chat(ws, "m0", "oi")  # warms the tool catalog while the MCP server is up
        assert collect_reply(ws, "m0")[-1]["type"] == "done"
    try:
        # The MCP server is down now; the catalog is still cached, so the tool call fails.
        chat(ws, "m1", "perfil")
        reply = collect_reply(ws, "m1")
        assert reply[-1]["type"] == "error"
        assert reply[-1]["error"]["code"] == "unavailable" and reply[-1]["retry_after"] == 30
        assert reply[-1]["correlation_id"] == reply[0]["correlation_id"]
        # Still usable, and health is unaffected.
        chat(ws, "m2", "oi")
        assert collect_reply(ws, "m2")[-1]["type"] == "done"
        assert client.get("/healthz").status_code == 200
    finally:
        ws_cm.__exit__(None, None, None)
        client.__exit__(None, None, None)
    assert events(logs, "chat.failed")[-1]["error_code"] == "unavailable"


def test_reply_deadline_is_a_timeout_event(mcp_stub: StubMcp, tmp_path: Path) -> None:
    async def stuck(*_: object) -> ModelTurn:
        await anyio.sleep(30)
        return text("tarde demais")

    harness = make_ws_harness(
        mcp_stub, FakeModel(respond=stuck), tmp_path, request_deadline_seconds=1.0
    )
    started = time.monotonic()
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "oi")
        reply = collect_reply(ws, "m1")
        assert reply[-1]["error"]["code"] == "timeout"
        assert time.monotonic() - started < 3
        send(ws, {"type": "stop", "id": "m1"})  # the connection is still open
        harness.model.respond = lambda *_: text("oi")
        chat(ws, "m2", "oi")
        assert collect_reply(ws, "m2")[-1]["type"] == "done"


def test_shared_reply_capacity_with_post(mcp_stub: StubMcp, tmp_path: Path) -> None:
    async def slow(*_: object) -> ModelTurn:
        await anyio.sleep(0.5)
        return text("oi")

    harness = make_ws_harness(mcp_stub, FakeModel(respond=slow), tmp_path, max_concurrent_chats=1)
    with TestClient(harness.app) as client, connect(client) as a, connect(client) as b:
        auth(a)
        auth(b)
        chat(a, "a1", "oi")
        assert recv(a)["type"] == "ack"
        chat(b, "b1", "oi")
        busy = recv(b)
        assert busy["error"]["code"] == "busy" and busy["retry_after"] == 5
        assert collect_reply(a, "a1")[-1]["type"] == "done"


@pytest.mark.parametrize("frame", [{"type": "stop", "id": "m1"}])
def test_unauthenticated_connection_is_not_counted_as_idle(
    mcp_stub: StubMcp, tmp_path: Path, frame: dict[str, str]
) -> None:
    # Before auth only the auth timeout applies (covered in test_ws_auth.py): a stop frame first
    # is a protocol error, not a quiet connection.
    harness = make_ws_harness(mcp_stub, ok_model(), tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        send(ws, frame)
        with pytest.raises(WebSocketDisconnect):
            while True:
                recv(ws)
