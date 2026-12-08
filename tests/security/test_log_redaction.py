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
