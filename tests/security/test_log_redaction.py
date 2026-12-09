"""SC-007 / FR-029: a full chat leaves no message text, tool data or token in the logs."""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from pathlib import Path

import pytest

from entrepataseturnos_agent.llm.port import ExchangeItem, ModelTurn, ToolSpec
from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel, text, tool, tool_rounds
from tests.support import sign
from tests.web.conftest import bearer, make_harness

pytestmark = pytest.mark.anyio

MESSAGE = "MENSAGEM-SECRETA-7a1f quero ver meus pets"
HISTORY_TEXT = "HISTORICO-SECRETO-93bc"
TOOL_ARGUMENT = "ARGUMENTO-SECRETO-55de"
TOOL_RESULT = "RESULTADO-SECRETO-c0ff"
REPLY = "RESPOSTA-SECRETA-be11"


def scripted(system: str, exchange: Sequence[ExchangeItem], tools: Sequence[ToolSpec]) -> ModelTurn:
    if not tool_rounds(exchange):
        return tool("stays_free_dates", {"start": TOOL_ARGUMENT, "end": "2027-01-31"})
    return text(REPLY)


async def test_a_full_chat_logs_nothing_personal(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    mcp_stub.results["stays_free_dates"] = lambda _a: {"free": [TOOL_RESULT]}
    token = sign(sub="31337")
    harness = make_harness(mcp_stub, FakeModel(respond=scripted), tmp_path)
    async with harness.client() as client:
        resp = await client.post(
            "/api/chat",
            json={
                "message": MESSAGE,
                "history": [{"role": "user", "text": HISTORY_TEXT}],
            },
            headers=bearer(token),
        )
        # and a rejected one, whose token must not be logged either
        forged = token[:-4] + "AAAA"
        await client.post("/api/chat", json={"message": MESSAGE}, headers=bearer(forged))
    await harness.mcp.aclose()
    assert resp.status_code == 200 and REPLY in resp.text
    assert mcp_stub.calls and mcp_stub.calls[0].arguments["start"] == TOOL_ARGUMENT

    captured = logs.getvalue()
    assert "audit.tool_call" in captured and "chat.completed" in captured
    for secret in (MESSAGE, HISTORY_TEXT, TOOL_ARGUMENT, TOOL_RESULT, REPLY, token, forged):
        assert secret not in captured, secret
    for part in token.split("."):
        assert part not in captured
    assert "eyJ" not in captured
    assert not re.search(r"(?i)bearer\s+\S", captured)
    assert "31337" not in captured  # the account id appears only as a pseudonym
    assert "service-token" not in captured  # the MCP service token


WS_FIELDS = {
    "ws.opened": {"connection_id"},
    "ws.refused": {"reason"},
    "ws.authenticated": {"connection_id", "user"},
    "ws.auth_rejected": {"connection_id", "reason"},
    "ws.closed": {"connection_id", "close_code", "reason", "duration_ms", "messages", "user"},
}
BASE_FIELDS = {"ts", "level", "event", "correlation_id", "service", "logger", "version"}


def test_a_full_websocket_session_logs_nothing_personal(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    """Spec 004 T038 (SC-006, FR-023): auth, refresh, a chat, a stop and a forged refresh."""
    import json

    from starlette.testclient import TestClient

    from tests.web.ws_support import (
        auth,
        collect_reply,
        connect,
        expect_close,
        make_ws_harness,
        send,
    )

    mcp_stub.results["stays_free_dates"] = lambda _a: {"free": [TOOL_RESULT]}
    first, fresh = sign(sub="31337"), sign(sub="31337", exp_in=1800)
    forged = fresh[:-4] + "AAAA"
    harness = make_ws_harness(mcp_stub, FakeModel(respond=scripted), tmp_path)
    with TestClient(harness.app) as client:
        with connect(client) as ws:
            auth(ws, first)
            auth(ws, fresh)
            send(
                ws,
                {
                    "type": "chat",
                    "id": "m1",
                    "message": MESSAGE,
                    "history": [{"role": "user", "text": HISTORY_TEXT}],
                },
            )
            reply = collect_reply(ws, "m1")
            send(ws, {"type": "stop", "id": "m1"})
            send(ws, {"type": "auth", "token": forged})
            expect_close(ws, 4401)
        with connect(client) as ws:  # a forged first auth
            send(ws, {"type": "auth", "token": forged})
            expect_close(ws, 4401)
    assert REPLY in "".join(e.get("text", "") for e in reply)

    captured = logs.getvalue()
    assert "ws.closed" in captured and "chat.completed" in captured
    for secret in (MESSAGE, HISTORY_TEXT, TOOL_ARGUMENT, TOOL_RESULT, REPLY, first, fresh, forged):
        assert secret not in captured, secret
    for token in (first, fresh):
        for part in token.split("."):
            assert part not in captured
    assert "eyJ" not in captured
    assert "31337" not in captured
    assert "service-token" not in captured
    for line in captured.splitlines():
        record = json.loads(line)
        allowed = WS_FIELDS.get(record["event"])
        if allowed is not None:
            assert set(record) - BASE_FIELDS <= allowed, record
