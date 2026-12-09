"""Spec 004 User Story 4: a release lets running replies finish, then says "reconnect" (T033)."""

from __future__ import annotations

import io
import socket
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel, text
from tests.support import sign
from tests.web.conftest import events
from tests.web.ws_raw_client import RawWs
from tests.web.ws_server import running
from tests.web.ws_support import make_ws_harness

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")

LONG = "Em janeiro há vagas de 6 a 12 e de 20 a 27."  # 44 chars


def connected(port: int) -> RawWs:
    ws = RawWs(port)
    ws.send_json({"type": "auth", "token": sign()})
    assert ws.recv()["type"] == "ready"
    return ws


def post_chat(port: int, results: list[int]) -> None:
    request = urllib.request.Request(  # noqa: S310 - local test server
        f"http://127.0.0.1:{port}/api/chat",
        data=b'{"message": "oi"}',
        headers={"Authorization": f"Bearer {sign()}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as resp:  # noqa: S310
        results.append(resp.status)


def test_drain_finishes_running_replies_then_closes_1012(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    # Each reply streams 44 chars, 2 at a time, 0.1 s apart: about 2.2 s.
    model = FakeModel(respond=lambda *_: text(LONG), delta_size=2, delta_delay=0.1)
    harness = make_ws_harness(mcp_stub, model, tmp_path)
    with running(harness) as server:
        idle = connected(server.port)
        busy = connected(server.port)
        busy.send_json({"type": "chat", "id": "m1", "message": "oi"})
        assert busy.recv()["type"] == "ack"
        assert busy.recv()["type"] == "delta"
        posted: list[int] = []
        poster = threading.Thread(target=post_chat, args=(server.port, posted))
        poster.start()
        time.sleep(0.3)  # the POST is in flight

        server.stop()

        # The idle socket is told to reconnect at once.
        started = time.monotonic()
        code, seen = idle.expect_close(timeout=2)
        assert code == 1012 and seen == []
        assert time.monotonic() - started < 1.0
        # New connections are refused while draining.
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", server.port), timeout=1).close()
        # The running reply finishes, then its socket is closed with 1012 too.
        code, rest = busy.expect_close(timeout=10)
        assert code == 1012
        assert [e["type"] for e in rest][-1] == "done" and rest[-1]["finish"] == "complete"
        text_sent = "".join(e["text"] for e in rest if e["type"] == "delta")
        assert LONG.endswith(text_sent) and len(text_sent) > 0

        poster.join(10)
        assert posted == [200]  # the POST in flight completed as well
        server.join()
    assert harness.state.draining
    closes = {e["close_code"] for e in events(logs, "ws.closed")}
    assert closes == {1012}


def test_drain_budget_cuts_a_long_reply(mcp_stub: StubMcp, tmp_path: Path) -> None:
    model = FakeModel(respond=lambda *_: text("x" * 400), delta_size=1, delta_delay=0.05)
    harness = make_ws_harness(mcp_stub, model, tmp_path)
    with running(harness, graceful_seconds=2) as server:
        ws = connected(server.port)
        ws.send_json({"type": "chat", "id": "m1", "message": "oi"})
        assert ws.recv()["type"] == "ack"
        started = time.monotonic()
        server.stop()
        code, rest = ws.expect_close(timeout=10)
        assert code == 1012
        assert rest[-1]["type"] == "error" and rest[-1]["error"]["code"] == "timeout"
        assert time.monotonic() - started < 5
        server.join()
