"""Request and reply bodies of ``POST /api/chat`` (data-model.md §2–§3).

Limits come from settings: validate with ``parse_chat_request(data, limits)`` so the configured
maxima apply. Unknown fields and non-string values are rejected (no coercion).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator


@dataclass(frozen=True)
class ChatLimits:
    max_message_chars: int = 4000
    max_history_turns: int = 50


def _limits(info: ValidationInfo) -> ChatLimits:
    context = info.context
    if isinstance(context, ChatLimits):
        return context
    return ChatLimits()


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    role: Literal["user", "assistant"]
    text: str

    @field_validator("text")
    @classmethod
    def _text(cls, value: str, info: ValidationInfo) -> str:
        if not 1 <= len(value) <= _limits(info).max_message_chars:
            raise ValueError("text length out of range")
        return value


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    message: str
    history: tuple[Turn, ...] = ()

    @field_validator("message")
    @classmethod
    def _message(cls, value: str, info: ValidationInfo) -> str:
        stripped = value.strip()
        if not 1 <= len(stripped) <= _limits(info).max_message_chars:
            raise ValueError("message length out of range")
        return stripped

    @field_validator("history", mode="before")
    @classmethod
    def _history(cls, value: Any, info: ValidationInfo) -> Any:
        if isinstance(value, list):
            if len(value) > _limits(info).max_history_turns:
                raise ValueError("too many history turns")
            return tuple(value)
        return value


def parse_chat_request(data: Any, limits: ChatLimits) -> ChatRequest:
    return ChatRequest.model_validate(data, context=limits)


class ReplyMessage(BaseModel):
    role: Literal["assistant"] = "assistant"
    text: str = Field(min_length=1)


class ChatReply(BaseModel):
    reply: ReplyMessage
    finish: Literal["complete", "limit"]
    correlation_id: str
