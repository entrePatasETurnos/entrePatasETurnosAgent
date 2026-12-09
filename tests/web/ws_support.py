"""Helpers to drive the chat WebSocket in-process (Starlette TestClient; spec 004)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
from starlette.applications import Starlette
from starlette.testclient import TestClient, WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from entrepataseturnos_agent.chat.service import ChatLimitsConfig, ChatService
from entrepataseturnos_agent.tools.catalog import ToolCatalog
from entrepataseturnos_agent.tools.client import McpClient, build_http_client
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from entrepataseturnos_agent.web.app import AppDeps, ServingState, create_app
from entrepataseturnos_agent.web.auth import JwtVerifier
from entrepataseturnos_agent.web.ws import ConnectionHub, WsSettings
from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel
from tests.support import ISSUER, MODEL, rsa_key, sign
from tests.web.conftest import DEFAULT_LIMITS

ORIGIN = "https://www.entrepataseturnos.com"
PATH = "/api/chat"
TIMEOUT = 10.0


class FakeClock:
    """A settable clock for timers and windows (``WsSettings.clock`` / ``wall``)."""

    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class WsHarness:
    app: Starlette
    model: FakeModel
    stub: StubMcp
    state: ServingState
    hub: ConnectionHub
    mcp: McpClient
    ws: WsSettings
    sessions: list[WebSocketTestSession] = field(default_factory=list)


def make_ws_harness(
    stub: StubMcp,
    model: FakeModel,
    tmp_path: Path,
    *,
    max_concurrent_chats: int = 16,
    ws: dict[str, Any] | None = None,
    **limits: float,
) -> WsHarness:
    token_file = tmp_path / "mcp-token"
    if not token_file.exists():
        token_file.write_text("service-token")
    mcp = McpClient(
        stub.url or "http://127.0.0.1:9/mcp", ENTREPATAS_MCP, build_http_client(token_file)
    )
    cfg = ChatLimitsConfig(**{**DEFAULT_LIMITS, **limits})  # type: ignore[arg-type]
    settings = WsSettings(**{"tick_seconds": 0.01, **(ws or {})})
    hub = ConnectionHub(settings.max_connections)
    state = ServingState()
    app = create_app(
        AppDeps(
            state=state,
            verifier=JwtVerifier(rsa_key().public_key(), ISSUER),
            chat=ChatService(model, MODEL, mcp, ToolCatalog(mcp), cfg),
            max_concurrent_chats=max_concurrent_chats,
            ws=settings,
            hub=hub,
        )
    )
    return WsHarness(app=app, model=model, stub=stub, state=state, hub=hub, mcp=mcp, ws=settings)


@contextmanager
def connect(
    client: TestClient, origin: str | None = ORIGIN, path: str = PATH
) -> Iterator[WebSocketTestSession]:
    headers = {"origin": origin} if origin is not None else {}
    with client.websocket_connect(path, headers=headers) as ws:
        yield ws


def receive_message(ws: WebSocketTestSession, timeout: float = TIMEOUT) -> dict[str, Any]:
    """The next ASGI message the app sent (an event or the close), waiting at most ``timeout``."""

    async def get() -> dict[str, Any]:
        with anyio.fail_after(timeout):
            message = await ws._send_rx.receive()
            return dict(message)

    return ws.portal.call(get)


def recv(ws: WebSocketTestSession, timeout: float = TIMEOUT) -> dict[str, Any]:
    """The next event; raises ``WebSocketDisconnect`` if the agent closed instead."""
    message = receive_message(ws, timeout)
    if message["type"] == "websocket.close":
        raise WebSocketDisconnect(code=message.get("code", 1000), reason=message.get("reason"))
    event: dict[str, Any] = json.loads(message["text"])
    return event


def expect_close(
    ws: WebSocketTestSession, code: int, timeout: float = TIMEOUT
) -> list[dict[str, Any]]:
    """Read events until the agent closes; assert the close code; return the events seen."""
    seen: list[dict[str, Any]] = []
    while True:
        message = receive_message(ws, timeout)
        if message["type"] == "websocket.close":
            assert message.get("code") == code, (message, seen)
            return seen
        seen.append(json.loads(message["text"]))


def send(ws: WebSocketTestSession, frame: dict[str, Any]) -> None:
    ws.send_text(json.dumps(frame, ensure_ascii=False))


def auth(ws: WebSocketTestSession, token: str | None = None) -> dict[str, Any]:
    send(ws, {"type": "auth", "token": token or sign()})
    event = recv(ws)
    assert event["type"] == "ready", event
    return event


def chat(
    ws: WebSocketTestSession,
    frame_id: str,
    message: str,
    history: list[dict[str, str]] | None = None,
) -> None:
    frame: dict[str, Any] = {"type": "chat", "id": frame_id, "message": message}
    if history is not None:
        frame["history"] = history
    send(ws, frame)


def collect_reply(
    ws: WebSocketTestSession, frame_id: str, timeout: float = TIMEOUT
) -> list[dict[str, Any]]:
    """Events for ``frame_id`` up to and including its final ``done`` or ``error``."""
    events: list[dict[str, Any]] = []
    while True:
        event = recv(ws, timeout)
        if event.get("id") != frame_id:
            continue
        events.append(event)
        if event["type"] in ("done", "error"):
            return events


def answer_text(events: list[dict[str, Any]]) -> str:
    return "".join(e["text"] for e in events if e["type"] == "delta")
