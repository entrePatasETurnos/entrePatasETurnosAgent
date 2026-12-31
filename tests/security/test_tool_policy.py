"""User Story 4: only read-only, allowlisted tools are offered or called (constitution III)."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest

from entrepataseturnos_agent.tools.catalog import ToolCatalog
from entrepataseturnos_agent.tools.client import McpClient, build_http_client
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from entrepataseturnos_agent.tools.toolbox import Toolbox
from tests.contract.mcp_stub import DESTRUCTIVE, WRITE, StubMcp, serve
from tests.support import caller
from tests.web.conftest import events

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


def toolbox_for(stub: StubMcp, tmp_path: Path) -> tuple[Toolbox, McpClient]:
    (tmp_path / "t").write_text("svc")
    client = McpClient(stub.url, ENTREPATAS_MCP, build_http_client(tmp_path / "t"))
    return Toolbox(client, ToolCatalog(client), timeout_seconds=5, result_max_bytes=32768), client


@pytest.mark.parametrize(
    "name,arguments,outcome,message",
    [
        ("stays_cancel", {"id": 42}, "refused", "not available"),
        ("hello", {"name": "a"}, "refused", "not available"),
        ("pets_photo_get", {"id": 1}, "refused", "not available"),
        ("stays_free_dates", {"start": "2027-01-01"}, "invalid_arguments", "end"),
        ("pets_get", {"id": "abc"}, "invalid_arguments", "id"),
    ],
)
async def test_calls_outside_policy_never_reach_the_server(
    mcp_stub: StubMcp,
    tmp_path: Path,
    logs: io.StringIO,
    name: str,
    arguments: dict[str, Any],
    outcome: str,
    message: str,
) -> None:
    tools, client = toolbox_for(mcp_stub, tmp_path)
    answer = await tools.call(name, arguments, caller())
    await client.aclose()
    assert answer.is_error and message in answer.text
    assert [a["outcome"] for a in events(logs, "audit.tool_call")] == [outcome]
    assert not any(r.rpc_method == "tools/call" for r in mcp_stub.http)


async def test_an_allowed_call_runs_as_the_person(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    tools, client = toolbox_for(mcp_stub, tmp_path)
    who = caller("7")
    answer = await tools.call("pets_get", {"id": 1}, who)
    await client.aclose()
    assert not answer.is_error and answer.text
    assert [c.meta_token for c in mcp_stub.calls] == [who.access_token.get_secret_value()]
    assert [a["outcome"] for a in events(logs, "audit.tool_call")] == ["ok"]


async def test_weird_tool_names_are_not_logged(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    weird = 'stays_cancel"; DROP TABLE --'
    tools, client = toolbox_for(mcp_stub, tmp_path)
    await tools.call(weird, {}, caller())
    await client.aclose()
    assert events(logs, "audit.tool_call")[0]["tool"] == "(invalid)"
    assert weird not in logs.getvalue()
