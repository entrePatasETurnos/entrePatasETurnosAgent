"""SC-007 / FR-029: a full chat leaves no message text, tool data or token in the logs."""

from __future__ import annotations

import io
from pathlib import Path

from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeCore
from tests.support import sign

MESSAGE = "MENSAGEM-SECRETA-7a1f quero ver meus pets"
HISTORY_TEXT = "HISTORICO-SECRETO-93bc"
TOOL_ARGUMENT = "ARGUMENTO-SECRETO-55de"
TOOL_RESULT = "RESULTADO-SECRETO-c0ff"
REPLY = "RESPOSTA-SECRETA-be11"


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
    harness = make_ws_harness(
        mcp_stub,
        FakeCore(
            REPLY,
            tool="stays_free_dates",
            arguments={"start": TOOL_ARGUMENT, "end": "2027-01-31"},
        ),
        tmp_path,
    )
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

    assert mcp_stub.calls[0].arguments["start"] == TOOL_ARGUMENT

    captured = logs.getvalue()
    assert (
        "audit.tool_call" in captured and "ws.closed" in captured and "chat.completed" in captured
    )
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
