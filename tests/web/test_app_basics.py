"""The app's always-on behaviour: health, unknown paths/methods, error shape.

See contracts/chat-api.md (spec 003).
"""

from __future__ import annotations

import io
import json
import re

import httpx2 as httpx
import pytest

from entrepataseturnos_agent.log import configure_logging
from entrepataseturnos_agent.web.app import AppDeps, ServingState, create_app
from entrepataseturnos_agent.web.auth import JwtVerifier

pytestmark = pytest.mark.anyio
HEX32 = re.compile(r"^[0-9a-f]{32}$")


@pytest.fixture
def logs() -> io.StringIO:
    buf = io.StringIO()
    configure_logging("DEBUG", stream=buf)
    return buf


@pytest.fixture
def state() -> ServingState:
    return ServingState()


@pytest.fixture
def client(state: ServingState, verifier: JwtVerifier) -> httpx.AsyncClient:
    app = create_app(AppDeps(state=state, verifier=verifier))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent")


def assert_error(resp: httpx.Response, status: int, code: str) -> dict[str, object]:
    assert resp.status_code == status
    assert resp.headers["content-type"].startswith("application/json")
    body = resp.json()
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert HEX32.match(body["correlation_id"])
    assert resp.headers["x-correlation-id"] == body["correlation_id"]
    return dict(body)


async def test_healthz_ok_and_head(client: httpx.AsyncClient) -> None:
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    head = await client.head("/healthz")
    assert head.status_code == 200
    assert head.content == b""


async def test_healthz_unavailable_while_draining(
    client: httpx.AsyncClient, state: ServingState
) -> None:
    state.draining = True
    resp = await client.get("/healthz")
    assert resp.status_code == 503
    assert resp.json() == {"status": "unavailable"}


async def test_healthz_is_not_logged(client: httpx.AsyncClient, logs: io.StringIO) -> None:
    await client.get("/healthz")
    await client.head("/healthz")
    assert logs.getvalue() == ""


async def test_unknown_path_is_json_404(client: httpx.AsyncClient) -> None:
    assert_error(await client.get("/nope"), 404, "not_found")
    assert_error(await client.post("/api/chat/extra"), 404, "not_found")
    assert_error(await client.post("/api/chatty"), 404, "not_found")


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "PATCH"])
async def test_wrong_method_on_chat_is_json_405(client: httpx.AsyncClient, method: str) -> None:
    resp = await client.request(method, "/api/chat")
    assert_error(resp, 405, "method_not_allowed")
    assert resp.headers["allow"] == "POST"


async def test_correlation_ids_are_per_request(client: httpx.AsyncClient) -> None:
    first = assert_error(await client.get("/nope"), 404, "not_found")
    second = assert_error(await client.get("/nope"), 404, "not_found")
    assert first["correlation_id"] != second["correlation_id"]


async def test_error_bodies_are_compact_json(client: httpx.AsyncClient) -> None:
    resp = await client.get("/nope")
    assert json.loads(resp.content) == resp.json()
    assert set(resp.json()) == {"error", "correlation_id"}
    assert set(resp.json()["error"]) == {"code", "message"}
