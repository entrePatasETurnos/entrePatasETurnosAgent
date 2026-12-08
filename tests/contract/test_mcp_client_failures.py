"""User Story 5: the MCP client under refusals and outages.

See contracts/mcp-client.md and research R7.
"""

from __future__ import annotations

import io
import socket
import time
from pathlib import Path

import pytest

from entrepataseturnos_agent.chat.prompt import FALLBACK_INSTRUCTIONS
from entrepataseturnos_agent.tools.catalog import ToolCatalog
from entrepataseturnos_agent.tools.client import (
    McpClient,
    McpUnauthorized,
    McpUnavailable,
    build_http_client,
)
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from tests.contract.mcp_stub import StubMcp, serve
from tests.fakes import FakeModel, text, tool
from tests.support import caller
from tests.web.conftest import bearer, events, make_harness

pytestmark = pytest.mark.anyio


def closed_port_url() -> str:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}/mcp"


async def test_one_401_rereads_the_rotated_token_and_succeeds(tmp_path: Path) -> None:
    token_file = tmp_path / "token"
    token_file.write_text("old-token")
    stub = StubMcp(accepted_tokens={"new-token"})

    def rotate() -> None:
        token_file.write_text("new-token")

    stub.on_unauthorized = rotate
    with serve(stub):
        client = McpClient(stub.url, ENTREPATAS_MCP, build_http_client(token_file))
        async with client.session() as session:
            result = await client.call_tool(session, "profile_me", {}, caller(), timeout=5)
        await client.aclose()
    assert not result.is_error
    statuses = [(r.authorization, r.status) for r in stub.http if r.rpc_method == "initialize"]
    assert statuses == [("Bearer old-token", 401), ("Bearer new-token", 200)]
    assert [c.authorization for c in stub.calls] == ["Bearer new-token"]


async def test_two_401_fail_as_unauthorized(tmp_path: Path) -> None:
    token_file = tmp_path / "token"
    token_file.write_text("refused-token")
    stub = StubMcp(accepted_tokens={"something-else"})
    with serve(stub):
        client = McpClient(stub.url, ENTREPATAS_MCP, build_http_client(token_file))
        with pytest.raises(McpUnauthorized):
            async with client.session():
                pass
        await client.aclose()
    assert [r.status for r in stub.http] == [401, 401]
    assert stub.calls == []


async def test_401_twice_during_a_chat_is_503_and_audited(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    model = FakeModel(script=[text("Olá"), tool("profile_me"), text("never")])
    harness = make_harness(mcp_stub, model, tmp_path)
    async with harness.client() as client:
        first = await client.post("/api/chat", json={"message": "oi"}, headers=bearer())
        mcp_stub.accepted_tokens = {"not-ours"}  # the server stops accepting the agent
        second = await client.post("/api/chat", json={"message": "meu perfil"}, headers=bearer())
    await harness.mcp.aclose()
    assert first.status_code == 200
    assert second.status_code == 503
    assert second.json()["error"]["code"] == "unavailable"
    assert events(logs, "audit.tool_call")[-1]["outcome"] == "unauthorized"


async def test_server_down_is_unavailable_quickly(tmp_path: Path) -> None:
    (tmp_path / "t").write_text("svc")
    client = McpClient(closed_port_url(), ENTREPATAS_MCP, build_http_client(tmp_path / "t"))
    started = time.monotonic()
    with pytest.raises(McpUnavailable):
        async with client.session(timeout=3):
            pass
    await client.aclose()
    assert time.monotonic() - started < 3


async def test_missing_token_file_is_unavailable(mcp_stub: StubMcp, tmp_path: Path) -> None:
    mcp_stub.accepted_tokens = {"svc"}
    client = McpClient(mcp_stub.url, ENTREPATAS_MCP, build_http_client(tmp_path / "absent"))
    with pytest.raises(McpUnavailable):
        async with client.session():
            pass
    await client.aclose()
    assert all(r.authorization is None for r in mcp_stub.http)


async def test_stale_catalog_is_kept_when_a_refresh_fails(tmp_path: Path) -> None:
    (tmp_path / "t").write_text("svc")
    now = [0.0]
    stub = StubMcp()
    with serve(stub):
        client = McpClient(stub.url, ENTREPATAS_MCP, build_http_client(tmp_path / "t"))
        catalog = ToolCatalog(client, clock=lambda: now[0])
        fresh = await catalog.get(timeout=5)
    now[0] += 301  # stale, and the server is gone
    stale = await catalog.get(timeout=2)
    await client.aclose()
    assert stale is fresh
    assert "stays_free_dates" in stale.names


async def test_never_fetched_and_down_uses_the_fallback(tmp_path: Path) -> None:
    (tmp_path / "t").write_text("svc")
    client = McpClient(closed_port_url(), ENTREPATAS_MCP, build_http_client(tmp_path / "t"))
    entry = await ToolCatalog(client).get(timeout=2)
    await client.aclose()
    assert entry.instructions == FALLBACK_INSTRUCTIONS
    assert entry.tools == ()
    assert entry.fetched is False
