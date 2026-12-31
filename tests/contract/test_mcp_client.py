"""How the agent talks to the MCP server (contracts/mcp-client.md), against a real SDK stub."""

from __future__ import annotations

from pathlib import Path

import pytest

from entrepataseturnos_agent.log import new_request_correlation_id
from entrepataseturnos_agent.tools.catalog import ToolCatalog
from entrepataseturnos_agent.tools.client import McpClient, build_http_client
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from tests.contract.mcp_stub import STUB_INSTRUCTIONS, StubMcp
from tests.support import caller

pytestmark = pytest.mark.anyio


def client_for(stub: StubMcp, token_file: Path) -> McpClient:
    return McpClient(stub.url, ENTREPATAS_MCP, build_http_client(token_file))


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    path = tmp_path / "token"
    path.write_text("service-token-1\n")
    return path


async def test_service_token_is_read_on_every_request(mcp_stub: StubMcp, token_file: Path) -> None:
    client = client_for(mcp_stub, token_file)
    who = caller()
    async with client.session() as session:
        await client.call_tool(session, "profile_me", {}, who, timeout=5)
        token_file.write_text("service-token-2")  # the kubelet rotated it
        await client.call_tool(session, "profile_me", {}, who, timeout=5)
    await client.aclose()
    assert [c.authorization for c in mcp_stub.calls] == [
        "Bearer service-token-1",
        "Bearer service-token-2",
    ]
    assert all(r.authorization for r in mcp_stub.http if r.method == "POST")


async def test_callers_token_travels_only_in_meta(mcp_stub: StubMcp, token_file: Path) -> None:
    client = client_for(mcp_stub, token_file)
    alice, bob = caller("1"), caller("2")
    async with client.session() as session:
        await client.call_tool(session, "stays_free_dates", {"start": "a", "end": "b"}, alice, 5)
        await client.call_tool(session, "profile_me", {}, bob, 5)
    await client.aclose()
    assert mcp_stub.calls[0].meta_token == alice.access_token.get_secret_value()
    assert mcp_stub.calls[1].meta_token == bob.access_token.get_secret_value()
    assert mcp_stub.calls[0].arguments == {"start": "a", "end": "b"}
    for call in mcp_stub.calls:
        assert alice.access_token.get_secret_value() not in str(call.arguments)
        assert call.authorization == "Bearer service-token-1"  # never the person's token


async def test_correlation_id_is_forwarded(mcp_stub: StubMcp, token_file: Path) -> None:
    correlation_id = new_request_correlation_id()
    client = client_for(mcp_stub, token_file)
    async with client.session() as session:
        await client.call_tool(session, "profile_me", {}, caller(), 5)
    await client.aclose()
    assert mcp_stub.calls[0].correlation_id == correlation_id
    assert {r.correlation_id for r in mcp_stub.http} == {correlation_id}


async def test_catalog_is_cached_for_five_minutes(mcp_stub: StubMcp, token_file: Path) -> None:
    now = [1000.0]
    client = client_for(mcp_stub, token_file)
    catalog = ToolCatalog(client, clock=lambda: now[0])

    first = await catalog.get(timeout=5)
    second = await catalog.get(timeout=5)
    assert first is second
    assert mcp_stub.rpc_count("initialize") == 1
    assert mcp_stub.rpc_count("tools/list") == 1
    assert first.instructions == STUB_INSTRUCTIONS

    now[0] += 301
    await catalog.get(timeout=5)
    assert mcp_stub.rpc_count("tools/list") == 2
    await client.aclose()


async def test_offered_tools_are_allowlist_intersect_listed(
    mcp_stub: StubMcp, token_file: Path
) -> None:
    client = client_for(mcp_stub, token_file)
    entry = await ToolCatalog(client).get(timeout=5)
    await client.aclose()
    # The stub also lists stays_cancel (destructive), pets_photo_get and hello: never offered.
    assert entry.names == {
        "stays_free_dates",
        "stays_list_mine",
        "profile_me",
        "pets_get",
        "pets_list_all",
    }
    schemas = {t.name: t.input_schema for t in entry.tools}
    assert schemas["stays_free_dates"]["type"] == "object"
    assert set(schemas["stays_free_dates"]["required"]) == {"start", "end"}
