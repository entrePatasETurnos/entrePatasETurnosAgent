"""Spec 004 FR-019: keep-alive pings keep idle sockets open and detect vanished clients (T034)."""

from __future__ import annotations

import io
import time
from pathlib import Path

import pytest

from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel, text
from tests.support import sign
from tests.web.conftest import events
from tests.web.ws_raw_client import RawWs
from tests.web.ws_server import running
from tests.web.ws_support import make_ws_harness

PING = 0.5


def test_idle_client_answering_pings_stays_open(mcp_stub: StubMcp, tmp_path: Path) -> None:
    harness = make_ws_harness(mcp_stub, FakeModel(respond=lambda *_: text("oi")), tmp_path)
    with running(harness, ping_interval=PING) as server:
        ws = RawWs(server.port)
        ws.send_json({"type": "auth", "token": sign()})
        assert ws.recv()["type"] == "ready"
        with pytest.raises(TimeoutError):
            ws.recv(timeout=PING * 4)  # nothing to read but pings, which are answered
        assert ws.pings >= 3
        ws.send_json({"type": "chat", "id": "m1", "message": "oi"})
        while ws.recv()["type"] != "done":
            pass
        ws.close()


def test_vanished_client_is_dropped_and_its_reply_cancelled(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    model = FakeModel(respond=lambda *_: text("x" * 400), delta_size=1, delta_delay=0.05)
    harness = make_ws_harness(mcp_stub, model, tmp_path)
    with running(harness, ping_interval=PING) as server:
        ws = RawWs(server.port, answer_pings=False)
        ws.send_json({"type": "auth", "token": sign()})
        assert ws.recv()["type"] == "ready"
        ws.send_json({"type": "chat", "id": "m1", "message": "oi"})
        # From here on the client reads nothing and answers no ping.
        deadline = time.monotonic() + PING * 2 + 2
        while not events(logs, "ws.closed") and time.monotonic() < deadline:
            time.sleep(0.05)
        assert events(logs, "ws.closed"), "the vanished client was not dropped"
        assert [c["reason"] for c in events(logs, "chat.cancelled")] == ["disconnect"]
        ws.sock.close()
