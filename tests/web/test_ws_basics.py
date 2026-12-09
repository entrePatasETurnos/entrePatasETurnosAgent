"""Spec 004: the WebSocket handshake on /api/chat, next to the unchanged POST (T009)."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel, text
from tests.web.conftest import events
from tests.web.ws_support import ORIGIN, auth, connect, make_ws_harness


@pytest.fixture
def client(mcp_stub: StubMcp, tmp_path: Path) -> TestClient:
    harness = make_ws_harness(mcp_stub, FakeModel(respond=lambda *_: text("oi")), tmp_path)
    return TestClient(harness.app)


def test_handshake_with_allowed_origin_is_accepted(client: TestClient, logs: io.StringIO) -> None:
    with connect(client) as ws:
        auth(ws)
    assert len(events(logs, "ws.opened")) == 1
    closed = events(logs, "ws.closed")
    assert len(closed) == 1 and closed[0]["user"] is not None


@pytest.mark.parametrize(
    "origin", [None, "https://evil.example", "http://www.entrepataseturnos.com"]
)
def test_handshake_from_other_origins_is_refused(
    client: TestClient, logs: io.StringIO, origin: str | None
) -> None:
    with pytest.raises(WebSocketDisconnect), connect(client, origin=origin):
        pass  # pragma: no cover - refused before accept
    assert events(logs, "ws.opened") == []
    refused = events(logs, "ws.refused")
    assert [r["reason"] for r in refused] == ["origin"]
    assert "origin" not in refused[0] or refused[0].get("origin") is None


def test_origin_comparison_ignores_case(client: TestClient) -> None:
    with connect(client, origin=ORIGIN.upper().replace("HTTPS", "https")) as ws:
        auth(ws)


def test_handshake_on_an_unknown_path_is_refused(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect), connect(client, path="/api/chat/x"):
        pass  # pragma: no cover


def test_post_is_unchanged(client: TestClient) -> None:
    resp = client.post("/api/chat", json={})
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"].startswith("Bearer")
    assert resp.json()["error"]["code"] == "unauthorized"


def test_plain_get_is_405_allowing_post(client: TestClient) -> None:
    resp = client.get("/api/chat")
    assert resp.status_code == 405
    assert resp.headers["allow"] == "POST"
    assert resp.json()["error"]["code"] == "method_not_allowed"
