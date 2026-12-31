"""Spec 004 data-model.md §1–2: client frames are strict; server events have one exact shape."""

from __future__ import annotations

import json

import pytest

from entrepataseturnos_agent.web.schemas import ChatLimits
from entrepataseturnos_agent.web.ws import (
    AuthFrame,
    ChatFrame,
    FrameError,
    StopFrame,
    ack_event,
    activity_event,
    delta_event,
    done_event,
    error_event,
    parse_client_frame,
    ready_event,
)
from tests.support import sign

LIMITS = ChatLimits(max_message_chars=20, max_history_turns=2)


def parse(frame: object) -> object:
    return parse_client_frame(json.dumps(frame), LIMITS)


def test_auth_frame() -> None:
    token = sign()
    frame = parse({"type": "auth", "token": token})
    assert isinstance(frame, AuthFrame) and frame.token == token
    assert token not in repr(frame)


@pytest.mark.parametrize(
    "token",
    ["", "a.b", "a.b.c.d", "a.b.c d", "a.b.c=", "x" * 8193 + ".y.z", 42, None],
)
def test_auth_frame_token_syntax(token: object) -> None:
    with pytest.raises(FrameError):
        parse({"type": "auth", "token": token})


def test_chat_frame() -> None:
    frame = parse(
        {
            "type": "chat",
            "id": "m-1_A",
            "message": "  oi  ",
            "session_id": "s-1",
            "history": [{"role": "user", "text": "a"}, {"role": "assistant", "text": "b"}],
        }
    )
    assert isinstance(frame, ChatFrame)
    assert frame.id == "m-1_A"
    assert frame.request.message == "oi" and frame.request.session_id == "s-1"
    assert [t.role for t in frame.request.history] == ["user", "assistant"]


@pytest.mark.parametrize(
    "frame",
    [
        {"type": "chat", "message": "oi"},  # no id
        {"type": "chat", "id": "", "message": "oi"},
        {"type": "chat", "id": "x" * 65, "message": "oi"},
        {"type": "chat", "id": "a b", "message": "oi"},
        {"type": "chat", "id": 1, "message": "oi"},
        {"type": "chat", "id": "m1", "message": "   "},
        {"type": "chat", "id": "m1", "message": "x" * 21},  # > max_message_chars
        {
            "type": "chat",
            "id": "m1",
            "message": "oi",
            "history": [{"role": "user", "text": "a"}] * 3,
        },
        {"type": "chat", "id": "m1", "message": "oi", "history": [{"role": "system", "text": "a"}]},
        {"type": "chat", "id": "m1", "message": "oi", "history": [{"role": "tool", "text": "a"}]},
        {"type": "chat", "id": "m1", "message": "oi", "extra": 1},
    ],
)
def test_chat_frame_rules(frame: dict[str, object]) -> None:
    with pytest.raises(FrameError):
        parse(frame)


def test_invalid_chat_frame_keeps_its_id_when_valid() -> None:
    with pytest.raises(FrameError) as exc:
        parse({"type": "chat", "id": "m7", "message": ""})
    assert exc.value.frame_id == "m7"


def test_stop_frame() -> None:
    frame = parse({"type": "stop", "id": "m1"})
    assert isinstance(frame, StopFrame) and frame.id == "m1"


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        '"auth"',
        "{}",
        '{"type": "hello"}',
        '{"type": "stop", "id": "m1", "x": 1}',
        '{"type": "stop", "id": "a b"}',
        '{"type": "auth", "token": "a.b.c", "x": 1}',
    ],
)
def test_malformed_frames(raw: str) -> None:
    with pytest.raises(FrameError):
        parse_client_frame(raw, LIMITS)


def test_event_shapes() -> None:
    assert ready_event(1796745600.0) == {"type": "ready", "expires_at": 1796745600}
    assert ack_event("m1", "c" * 32) == {"type": "ack", "id": "m1", "correlation_id": "c" * 32}
    assert activity_event("m1", "availability", "Consultando disponibilidade…") == {
        "type": "activity",
        "id": "m1",
        "kind": "availability",
        "label": "Consultando disponibilidade…",
    }
    assert delta_event("m1", "Olá") == {"type": "delta", "id": "m1", "text": "Olá"}
    assert done_event("m1", "c1", "cancelled") == {
        "type": "done",
        "id": "m1",
        "correlation_id": "c1",
        "finish": "cancelled",
    }


def test_error_event_omits_absent_keys() -> None:
    assert error_event("unauthorized") == {
        "type": "error",
        "error": {"code": "unauthorized", "message": "A valid sign-in token is required."},
    }
    event = error_event("unavailable", frame_id="m1", correlation_id="c1", retry_after=30)
    assert event["id"] == "m1" and event["correlation_id"] == "c1" and event["retry_after"] == 30
    assert event["error"]["code"] == "unavailable"
