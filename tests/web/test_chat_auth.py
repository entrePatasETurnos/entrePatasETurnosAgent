"""User Story 1: unauthenticated callers are refused before anything runs.

Mirrors the deploy repo's release gate (scripts/validate.sh ``check_agent_chat``): ``POST {}``
without a token, and with a token signed by an unrelated RSA key, must both be the agent's
JSON ``401`` with ``WWW-Authenticate: Bearer``.
"""

from __future__ import annotations

import io
import json
import time

import httpx2 as httpx
import pytest

from entrepataseturnos_agent.web.app import AppDeps, ServingState, create_app
from entrepataseturnos_agent.web.auth import JwtVerifier
from tests.support import ISSUER, rsa_key, sign
from tests.web.conftest import client_for

pytestmark = pytest.mark.anyio


@pytest.fixture
def client(verifier: JwtVerifier) -> httpx.AsyncClient:
    return client_for(create_app(AppDeps(state=ServingState(), verifier=verifier)))


def assert_unauthorized(resp: httpx.Response) -> dict[str, object]:
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"].startswith("Bearer")
    assert resp.headers["content-type"].startswith("application/json")
    body = resp.json()
    assert body["error"]["code"] == "unauthorized"
    assert len(body["correlation_id"]) == 32
    return dict(body)


def events(buf: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buf.getvalue().splitlines() if line]


async def test_gate_no_token(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/chat", json={})
    assert_unauthorized(resp)


async def test_gate_token_from_unrelated_key(client: httpx.AsyncClient) -> None:
    forged = sign(rsa_key(slot=7), sub="eptu-validate", iss=ISSUER, exp_in=300)
    resp = await client.post("/api/chat", json={}, headers={"Authorization": f"Bearer {forged}"})
    assert_unauthorized(resp)


async def test_auth_runs_before_the_body_is_read(client: httpx.AsyncClient) -> None:
    resp = await client.post(
        "/api/chat", content=b"{not json", headers={"Content-Type": "application/json"}
    )
    assert_unauthorized(resp)


@pytest.mark.parametrize(
    "header",
    [
        None,
        "Basic dXNlcjpwYXNz",
        "Bearer not-a-jwt",
        "Bearer " + sign(exp_in=-120),
        "Bearer " + sign(iss="https://evil.example"),
        "Bearer " + sign(rsa_key(slot=3)),
    ],
    ids=["none", "basic", "malformed", "expired", "wrong-issuer", "other-key"],
)
async def test_every_rejection_has_the_same_body(
    client: httpx.AsyncClient, header: str | None
) -> None:
    headers = {"Authorization": header} if header else {}
    resp = await client.post("/api/chat", json={"message": "oi"}, headers=headers)
    body = assert_unauthorized(resp)
    reference = assert_unauthorized(await client.post("/api/chat", json={}))
    assert body["error"] == reference["error"]


async def test_rejection_is_logged_with_reason_and_costs_nothing(
    client: httpx.AsyncClient, logs: io.StringIO
) -> None:
    started = time.monotonic()
    await client.post(
        "/api/chat", json={}, headers={"Authorization": "Bearer " + sign(exp_in=-120)}
    )
    assert time.monotonic() - started < 1.0  # SC-002
    recorded = events(logs)
    rejected = [e for e in recorded if e["event"] == "auth.rejected"]
    assert len(rejected) == 1 and rejected[0]["reason"] == "expired"
    assert not [e for e in recorded if str(e["event"]).startswith("audit.")]


async def test_valid_token_passes_auth(client: httpx.AsyncClient) -> None:
    # US1 alone: past authentication the chat is not wired yet (placeholder), but it is not a 401.
    resp = await client.post(
        "/api/chat", json={"message": "oi"}, headers={"Authorization": f"Bearer {sign()}"}
    )
    assert resp.status_code != 401
