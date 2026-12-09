"""Spec 004 User Story 2: only signed-in people can hold a connection (T022)."""

from __future__ import annotations

import io
import time
from pathlib import Path

import jwt
import pytest
from starlette.testclient import TestClient

from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel, text
from tests.support import ISSUER, rsa_key, sign
from tests.web.conftest import events
from tests.web.ws_support import ORIGIN, connect, expect_close, make_ws_harness, recv, send

UNAUTHORIZED = {"code": "unauthorized", "message": "A valid sign-in token is required."}


def forged_tokens() -> dict[str, str]:
    return {
        "malformed": "abc.def.ghi",
        "expired": sign(exp_in=-61),
        "wrong_issuer": sign(iss="https://entrepataseturnos.test/"),
        "foreign_key": sign(rsa_key(slot=7)),
        "alg_none": jwt.encode(
            {"sub": "42", "iss": ISSUER, "exp": int(time.time()) + 900},
            None,  # type: ignore[arg-type]
            algorithm="none",
        ),
        # HMAC with the public PEM as secret is covered by tests/unit/test_auth.py (003).
        "hs256": jwt.encode(
            {"sub": "42", "iss": ISSUER, "exp": int(time.time()) + 900},
            "a-shared-secret-of-thirty-two-bytes!",
            algorithm="HS256",
        ),
        "audience": sign(aud="someone"),
        "no_sub": sign(sub=None),
        "no_exp": sign(exp_in=None),
    }


@pytest.fixture
def setup(mcp_stub: StubMcp, tmp_path: Path) -> tuple[TestClient, FakeModel, StubMcp]:
    model = FakeModel(respond=lambda *_: text("oi"))
    harness = make_ws_harness(mcp_stub, model, tmp_path, ws={"auth_timeout_seconds": 1.0})
    return TestClient(harness.app), model, mcp_stub


def assert_nothing_ran(model: FakeModel, stub: StubMcp, logs: io.StringIO) -> None:
    assert model.calls == []
    assert stub.calls == [] and stub.http == []
    assert events(logs, "audit.model_call") == [] and events(logs, "audit.tool_call") == []


@pytest.mark.parametrize("name", sorted(forged_tokens()))
def test_bad_tokens_are_refused_with_4401(
    setup: tuple[TestClient, FakeModel, StubMcp], logs: io.StringIO, name: str
) -> None:
    client, model, stub = setup
    token = forged_tokens()[name]
    with connect(client) as ws:
        send(ws, {"type": "auth", "token": token})
        seen = expect_close(ws, 4401)
    assert seen == [{"type": "error", "error": UNAUTHORIZED}]
    assert_nothing_ran(model, stub, logs)
    rejected = events(logs, "ws.auth_rejected")
    assert len(rejected) == 1 and rejected[0]["reason"]
    assert token not in logs.getvalue()


@pytest.mark.parametrize(
    "first",
    [
        {"type": "chat", "id": "m1", "message": "oi"},
        {"type": "stop", "id": "m1"},
        {"type": "auth"},
        {"type": "auth", "token": 42},
    ],
)
def test_first_frame_must_be_auth(
    setup: tuple[TestClient, FakeModel, StubMcp], logs: io.StringIO, first: dict[str, object]
) -> None:
    client, model, stub = setup
    with connect(client) as ws:
        send(ws, first)
        assert expect_close(ws, 4401) == [{"type": "error", "error": UNAUTHORIZED}]
    assert_nothing_ran(model, stub, logs)


def test_invalid_json_first_is_refused(
    setup: tuple[TestClient, FakeModel, StubMcp], logs: io.StringIO
) -> None:
    client, model, stub = setup
    with connect(client) as ws:
        ws.send_text("not json")
        expect_close(ws, 4401)
    assert_nothing_ran(model, stub, logs)


def test_silence_is_closed_after_the_auth_timeout(
    setup: tuple[TestClient, FakeModel, StubMcp], logs: io.StringIO
) -> None:
    client, model, stub = setup
    started = time.monotonic()
    with connect(client) as ws:
        assert expect_close(ws, 4401, timeout=5) == [{"type": "error", "error": UNAUTHORIZED}]
    assert 0.9 <= time.monotonic() - started < 3
    assert [r["reason"] for r in events(logs, "ws.auth_rejected")] == ["timeout"]
    assert_nothing_ran(model, stub, logs)


def test_token_in_the_query_string_is_ignored(
    setup: tuple[TestClient, FakeModel, StubMcp], logs: io.StringIO
) -> None:
    client, model, stub = setup
    with connect(client, path=f"/api/chat?token={sign()}") as ws:
        send(ws, {"type": "chat", "id": "m1", "message": "oi"})
        expect_close(ws, 4401)
    assert_nothing_ran(model, stub, logs)


def test_valid_token_gets_ready_with_its_expiry(
    setup: tuple[TestClient, FakeModel, StubMcp], logs: io.StringIO
) -> None:
    client, _, _ = setup
    token = sign(exp_in=600)
    exp = jwt.decode(token, options={"verify_signature": False})["exp"]
    with connect(client, origin=ORIGIN) as ws:
        send(ws, {"type": "auth", "token": token})
        assert recv(ws) == {"type": "ready", "expires_at": exp}
    authenticated = events(logs, "ws.authenticated")
    assert len(authenticated) == 1 and len(authenticated[0]["user"]) == 16
    assert token not in logs.getvalue()
