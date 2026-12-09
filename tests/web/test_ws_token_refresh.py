"""Spec 004 User Story 2: tokens expire on a long connection and can be refreshed (T023)."""

from __future__ import annotations

import io
import time
from pathlib import Path

from starlette.testclient import TestClient

from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel, text, tool, tool_rounds
from tests.support import sign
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


def profile_then_answer(system: str, exchange: object, tools: object) -> object:
    return tool("profile_me") if not tool_rounds(exchange) else text("Pronto.")  # type: ignore[arg-type]


def harness(mcp_stub: StubMcp, tmp_path: Path, wall: FakeClock) -> tuple[TestClient, FakeModel]:
    model = FakeModel(respond=profile_then_answer)  # type: ignore[arg-type]
    h = make_ws_harness(mcp_stub, model, tmp_path, ws={"wall": wall})
    return TestClient(h.app), model


def test_expired_token_stops_messages_until_refreshed(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    wall = FakeClock(time.time())
    client, model = harness(mcp_stub, tmp_path, wall)
    old, new = sign(sub="42", exp_in=300), sign(sub="42", exp_in=900)
    with connect(client) as ws:
        auth(ws, old)
        wall.advance(300 + 61)  # past exp + the 60 s leeway
        chat(ws, "m1", "oi")
        assert recv(ws) == {
            "type": "error",
            "id": "m1",
            "error": {
                "code": "token_expired",
                "message": "Your sign-in expired. Refresh it to continue.",
            },
        }
        assert model.calls == [] and mcp_stub.calls == []

        ready = auth(ws, new)  # same person, fresh token: the connection carries on
        assert ready["type"] == "ready"
        chat(ws, "m2", "oi")
        assert collect_reply(ws, "m2")[-1]["type"] == "done"
    assert [c.meta_token for c in mcp_stub.calls] == [new]
    assert len(events(logs, "ws.authenticated")) == 2


def test_within_the_leeway_the_message_runs(mcp_stub: StubMcp, tmp_path: Path) -> None:
    wall = FakeClock(time.time())
    client, _ = harness(mcp_stub, tmp_path, wall)
    with connect(client) as ws:
        auth(ws, sign(exp_in=300))
        wall.advance(300 + 59)
        chat(ws, "m1", "oi")
        assert collect_reply(ws, "m1")[-1]["type"] == "done"


def test_refresh_for_another_person_closes(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    client, model = harness(mcp_stub, tmp_path, FakeClock(time.time()))
    with connect(client) as ws:
        auth(ws, sign(sub="42"))
        send(ws, {"type": "auth", "token": sign(sub="43")})
        expect_close(ws, 4401)
    assert model.calls == [] and mcp_stub.calls == []
    assert events(logs, "ws.auth_rejected")[-1]["reason"] == "different_subject"


def test_invalid_refresh_closes(mcp_stub: StubMcp, tmp_path: Path) -> None:
    client, _ = harness(mcp_stub, tmp_path, FakeClock(time.time()))
    with connect(client) as ws:
        auth(ws)
        send(ws, {"type": "auth", "token": sign(exp_in=-120)})
        expect_close(ws, 4401)
