"""User Story 4: only read-only, allowlisted tools are offered or called (constitution III)."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from entrepataseturnos_agent.llm.port import ModelTurn, ToolCall
from entrepataseturnos_agent.tools.catalog import ToolCatalog
from entrepataseturnos_agent.tools.client import McpClient, build_http_client
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from tests.contract.mcp_stub import DESTRUCTIVE, WRITE, StubMcp, serve
from tests.fakes import FakeModel, text, tool, tool_rounds
from tests.web.conftest import bearer, events, make_harness

pytestmark = pytest.mark.anyio


async def test_allowlisted_tool_with_write_markers_is_dropped_and_logged(
    tmp_path: Path, logs: io.StringIO
) -> None:
    (tmp_path / "t").write_text("svc")
    stub = StubMcp(annotations={"pets_get": WRITE, "profile_me": DESTRUCTIVE})
    with serve(stub):
        now = [0.0]
        client = McpClient(stub.url, ENTREPATAS_MCP, build_http_client(tmp_path / "t"))
        catalog = ToolCatalog(client, clock=lambda: now[0])
        entry = await catalog.get(timeout=5)
        await catalog.get(timeout=5)  # cached: no second drift line
        now[0] += 301
        await catalog.get(timeout=5)  # refreshed: drift logged again
        await client.aclose()
    assert "pets_get" not in entry.names and "profile_me" not in entry.names
    assert {"stays_free_dates", "stays_list_mine"} <= entry.names
    drift = events(logs, "tools.catalog_drift")
    assert len(drift) == 2
    assert set(drift[0]["not_read_only"]) == {"pets_get", "profile_me"}
    assert "accounts_list" in drift[0]["not_listed"]


async def test_tools_outside_the_allowlist_are_never_offered(
    mcp_stub: StubMcp, tmp_path: Path
) -> None:
    model = FakeModel(script=[text("Olá")])
    harness = make_harness(mcp_stub, model, tmp_path)
    async with harness.client() as client:
        await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
    await harness.mcp.aclose()
    offered = set(model.calls[0].tools)
    assert offered and offered <= ENTREPATAS_MCP.allowed_tools
    assert not offered & {"stays_cancel", "hello", "pets_photo_get"}


@pytest.mark.parametrize(
    "call,outcome,message",
    [
        (ToolCall("x1", "stays_cancel", {"id": 42}), "refused", "not available"),
        (ToolCall("x1", "hello", {"name": "a"}), "refused", "not available"),
        (ToolCall("x1", "pets_photo_get", {"id": 1}), "refused", "not available"),
        (ToolCall("x1", "stays_free_dates", {"start": "2027-01-01"}), "invalid_arguments", "end"),
        (ToolCall("x1", "pets_get", {"id": "abc"}), "invalid_arguments", "id"),
        (ToolCall("x1", "pets_get", {"id": 1, "extra": "x"}), "ok", ""),
        (ToolCall("x1", "pets_get", None), "invalid_arguments", "JSON object"),
    ],
    ids=[
        "destructive",
        "hello",
        "image-tool",
        "missing-arg",
        "wrong-type",
        "extra-arg-allowed-by-schema",
        "unparseable",
    ],
)
async def test_calls_outside_policy_never_reach_the_server(
    mcp_stub: StubMcp,
    tmp_path: Path,
    logs: io.StringIO,
    call: ToolCall,
    outcome: str,
    message: str,
) -> None:
    model = FakeModel(
        script=[ModelTurn(text=None, tool_calls=(call,), stop="tool_use"), text("Pronto.")]
    )
    harness = make_harness(mcp_stub, model, tmp_path)
    async with harness.client() as client:
        resp = await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
    await harness.mcp.aclose()
    assert resp.status_code == 200
    audit = events(logs, "audit.tool_call")
    assert len(audit) == 1 and audit[0]["outcome"] == outcome
    result = tool_rounds(model.calls[1].exchange)[0].results[0]
    if outcome == "ok":
        # Schemas without additionalProperties: false accept extra keys; the server decides.
        assert [c.name for c in mcp_stub.calls] == ["pets_get"]
        return
    assert mcp_stub.calls == []
    assert not any(r.rpc_method == "tools/call" for r in mcp_stub.http)
    assert result.is_error and 'status="error"' in result.content
    assert message in result.content


async def test_refused_tool_name_is_logged_only_when_name_like(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    weird = 'stays_cancel"; DROP TABLE --'
    model = FakeModel(script=[tool(weird, {}), text("ok")])
    harness = make_harness(mcp_stub, model, tmp_path)
    async with harness.client() as client:
        await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
    await harness.mcp.aclose()
    assert events(logs, "audit.tool_call")[0]["tool"] == "(invalid)"
    assert weird not in logs.getvalue()
