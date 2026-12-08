"""Fixtures for driving the Starlette app in-process (httpx2 ASGI transport, no sockets)."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
from starlette.applications import Starlette
from starlette.types import ASGIApp

from entrepataseturnos_agent.chat.service import ChatLimitsConfig, ChatService
from entrepataseturnos_agent.log import configure_logging
from entrepataseturnos_agent.tools.catalog import ToolCatalog
from entrepataseturnos_agent.tools.client import McpClient, build_http_client
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from entrepataseturnos_agent.web.app import AppDeps, ServingState, create_app
from entrepataseturnos_agent.web.auth import JwtVerifier
from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel
from tests.support import ISSUER, MODEL, rsa_key, sign


@pytest.fixture
def logs() -> io.StringIO:
    buf = io.StringIO()
    configure_logging("DEBUG", stream=buf)
    return buf


@pytest.fixture
def verifier() -> JwtVerifier:
    return JwtVerifier(rsa_key().public_key(), ISSUER)


def client_for(app: ASGIApp) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent")


DEFAULT_LIMITS = {
    "max_tool_calls": 8,
    "tool_timeout_seconds": 20.0,
    "tool_result_max_bytes": 32768,
    "model_timeout_seconds": 60.0,
    "request_deadline_seconds": 110.0,
    "max_output_tokens": 1024,
}


@dataclass
class ChatHarness:
    app: Starlette
    model: FakeModel
    stub: StubMcp
    state: ServingState
    mcp: McpClient

    def client(self) -> httpx.AsyncClient:
        return client_for(self.app)


def make_harness(
    stub: StubMcp,
    model: FakeModel,
    tmp_path: Path,
    *,
    max_concurrent_chats: int = 16,
    **limits: float,
) -> ChatHarness:
    token_file = tmp_path / "mcp-token"
    if not token_file.exists():
        token_file.write_text("service-token")
    mcp = McpClient(
        stub.url or "http://127.0.0.1:9/mcp", ENTREPATAS_MCP, build_http_client(token_file)
    )
    cfg = ChatLimitsConfig(**{**DEFAULT_LIMITS, **limits})  # type: ignore[arg-type]
    service = ChatService(model, MODEL, mcp, ToolCatalog(mcp), cfg)
    state = ServingState()
    app = create_app(
        AppDeps(
            state=state,
            verifier=JwtVerifier(rsa_key().public_key(), ISSUER),
            chat=service,
            max_concurrent_chats=max_concurrent_chats,
        )
    )
    return ChatHarness(app=app, model=model, stub=stub, state=state, mcp=mcp)


def bearer(token: str | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token or sign()}"}


def events(buf: io.StringIO, name: str | None = None) -> list[dict[str, Any]]:
    out = [json.loads(line) for line in buf.getvalue().splitlines() if line]
    return [e for e in out if name is None or e["event"] == name]
