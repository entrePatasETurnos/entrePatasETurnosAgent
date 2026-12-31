"""Spec 004 User Story 3: stop an answer; only one answer at a time (T030)."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path

import anyio
from starlette.testclient import TestClient

from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeCore
from tests.web.conftest import events
from tests.web.ws_support import (
    auth,
    chat,
    collect_reply,
    connect,
    make_ws_harness,
    receive_message,
    recv,
    send,
)


def test_stop_cancels_within_two_seconds(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    mcp_stub.tool_delay = 3.0
    core = FakeCore("Pronto.", tool="profile_me")
    harness = make_ws_harness(mcp_stub, core, tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "minhas reservas")
        assert recv(ws)["type"] == "ack"
        assert recv(ws)["type"] == "activity"  # the first tool is running (3 s)
        stopped = time.monotonic()
        send(ws, {"type": "stop", "id": "m1"})
        done = recv(ws, timeout=2.0)
        assert time.monotonic() - stopped < 2.0
        assert done["type"] == "done" and done["finish"] == "cancelled" and done["id"] == "m1"

        # The connection is usable again.
        core.tool = None
        chat(ws, "m2", "oi")
        assert collect_reply(ws, "m2")[-1]["finish"] == "complete"

    # The in-flight tool call was cancelled; no second tool or core call ever started.
    tools = events(logs, "audit.tool_call")
    assert [t["outcome"] for t in tools] == ["cancelled"]
    cancelled = events(logs, "chat.cancelled")
    assert [c["reason"] for c in cancelled] == ["stop"]


def test_stop_for_unknown_or_finished_reply_is_ignored(mcp_stub: StubMcp, tmp_path: Path) -> None:
    harness = make_ws_harness(mcp_stub, FakeCore(), tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "oi")
        collect_reply(ws, "m1")
        send(ws, {"type": "stop", "id": "m1"})
        send(ws, {"type": "stop", "id": "nope"})
        chat(ws, "m2", "oi")
        # Nothing was sent for the stops: the next event is m2's ack.
        ack = recv(ws)
        assert (ack["type"], ack["id"]) == ("ack", "m2")


def test_second_message_while_busy_gets_busy(mcp_stub: StubMcp, tmp_path: Path) -> None:
    async def slow() -> str:
        await anyio.sleep(0.5)
        return "primeira"

    harness = make_ws_harness(mcp_stub, FakeCore(slow), tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "um")
        chat(ws, "m2", "dois")
        seen = []
        while True:
            event = recv(ws)
            seen.append(event)
            if event.get("id") == "m1" and event["type"] == "done":
                break
    busy = [e for e in seen if e.get("id") == "m2"]
    assert busy == [
        {
            "type": "error",
            "id": "m2",
            "error": {
                "code": "busy",
                "message": "Too many conversations right now. Try again shortly.",
            },
        }
    ]
    assert seen[-1]["finish"] == "complete"


def test_client_close_cancels_the_reply_and_frees_the_slot(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    mcp_stub.tool_delay = 2.0
    core = FakeCore("Pronto.", tool="profile_me")
    harness = make_ws_harness(mcp_stub, core, tmp_path, max_concurrent_chats=1)
    with TestClient(harness.app) as client:
        with connect(client) as ws:
            auth(ws)
            chat(ws, "m1", "minhas reservas")
            assert recv(ws)["type"] == "ack"
            assert recv(ws)["type"] == "activity"
        # The socket closed mid-tool: the reply was cancelled and its slot released.
        deadline = time.monotonic() + 5
        while not events(logs, "chat.cancelled") and time.monotonic() < deadline:
            time.sleep(0.02)
        assert [c["reason"] for c in events(logs, "chat.cancelled")] == ["disconnect"]
        assert len(core.calls) == 1

        core.tool = None
        with connect(client) as ws:
            auth(ws)
            chat(ws, "m2", "oi")
            assert collect_reply(ws, "m2")[-1]["type"] == "done"


def test_binary_frame_closes_with_1003(mcp_stub: StubMcp, tmp_path: Path) -> None:
    harness = make_ws_harness(mcp_stub, FakeCore(), tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        ws.send_bytes(json.dumps({"type": "chat", "id": "m1", "message": "oi"}).encode())
        message = receive_message(ws)
        assert message["type"] == "websocket.close" and message["code"] == 1003
