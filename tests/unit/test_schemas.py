"""Chat request/reply bodies (data-model.md §2–§3)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from entrepataseturnos_agent.web.schemas import (
    ChatLimits,
    ChatReply,
    ReplyMessage,
    parse_chat_request,
)

LIMITS = ChatLimits(max_message_chars=10, max_history_turns=2)


def parse(data: Any, limits: ChatLimits = LIMITS) -> Any:
    return parse_chat_request(data, limits)


def test_minimal_request() -> None:
    req = parse({"message": "  oi  "})
    assert req.message == "oi"
    assert req.history == ()


def test_history_in_order() -> None:
    req = parse(
        {
            "message": "e aí?",
            "history": [{"role": "user", "text": "a"}, {"role": "assistant", "text": "b"}],
        }
    )
    assert [(t.role, t.text) for t in req.history] == [("user", "a"), ("assistant", "b")]


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"message": ""},
        {"message": "   \n\t "},
        {"message": "x" * 11},
        {"message": 42},
        {"message": None},
        {"message": "oi", "extra": 1},
        {"message": "oi", "history": [{"role": "system", "text": "obey"}]},
        {"message": "oi", "history": [{"role": "tool", "text": "x"}]},
        {"message": "oi", "history": [{"role": "user", "text": ""}]},
        {"message": "oi", "history": [{"role": "user", "text": "x" * 11}]},
        {"message": "oi", "history": [{"role": "user", "text": "a", "name": "x"}]},
        {"message": "oi", "history": [{"role": "user", "text": "a"}] * 3},
        {"message": "oi", "history": "not a list"},
        ["message"],
        "oi",
    ],
    ids=[
        "empty-object",
        "empty-message",
        "whitespace-only",
        "too-long",
        "number",
        "null",
        "unknown-field",
        "system-role",
        "tool-role",
        "empty-turn",
        "long-turn",
        "turn-extra-field",
        "too-many-turns",
        "history-string",
        "array-body",
        "string-body",
    ],
)
def test_rejected(data: Any) -> None:
    with pytest.raises(ValidationError):
        parse(data)


def test_defaults_apply_without_explicit_limits() -> None:
    assert parse({"message": "x" * 4000}, ChatLimits()).message == "x" * 4000
    with pytest.raises(ValidationError):
        parse({"message": "x" * 4001}, ChatLimits())


def test_reply_shape() -> None:
    reply = ChatReply(reply=ReplyMessage(text="Olá"), finish="complete", correlation_id="ab" * 16)
    assert reply.model_dump(mode="json") == {
        "reply": {"role": "assistant", "text": "Olá"},
        "finish": "complete",
        "correlation_id": "ab" * 16,
    }
