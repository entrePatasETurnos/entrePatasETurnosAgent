"""Structured JSON logging with secret redaction (constitution Principle VII, research.md R8).

Every record is one JSON object per line on stdout. The message is the event name
(e.g. ``agent.ready``); extra fields come from ``extra={...}``. Redaction runs on the
fully serialized line, so no field can bypass it. Exceptions are reduced to their class
name: tracebacks and exception messages are never written.

Spec 003 (research R11): the correlation ID is per request. It lives in a ContextVar whose
default is the process-wide ID, so lifecycle events keep one value while every chat request
gets its own, also across the tasks it spawns. People are identified in logs only by
``pseudonym(sub)``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import sys
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, TextIO

from entrepataseturnos_agent import __version__

LOGGER_NAME = "entrepataseturnos_agent"
MASK = "***"

PROCESS_CORRELATION_ID = uuid.uuid4().hex
_CORRELATION_ID: ContextVar[str] = ContextVar("correlation_id", default=PROCESS_CORRELATION_ID)
# Per-process key: pseudonyms correlate within one pod's life and cannot be reversed by
# hashing candidate ids (numeric account ids are trivially enumerable).
_PSEUDONYM_KEY = secrets.token_bytes(32)

_SECRETS: set[str] = set()
_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),  # OpenAI (sk-..., sk-proj-...) and Anthropic (sk-ant-...)
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/\-]{8,}=*"),
    # JWTs (API access tokens, service-account tokens): header.payload[.signature]
    re.compile(r"eyJ[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]{4,}(?:\.[A-Za-z0-9_\-]*)?"),
)
_STANDARD_ATTRS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}


def new_request_correlation_id() -> str:
    """Start a new correlation scope for the current task (and the tasks it creates)."""
    value = uuid.uuid4().hex
    _CORRELATION_ID.set(value)
    return value


def current_correlation_id() -> str:
    return _CORRELATION_ID.get()


def pseudonym(subject: str) -> str:
    """A non-reversible, per-process identifier for a person (the only form that reaches logs)."""
    return hmac.new(_PSEUDONYM_KEY, subject.encode(), hashlib.sha256).hexdigest()[:16]


def register_secret(value: str | None) -> None:
    """Register a literal secret value to be masked in every subsequent log line."""
    if value and len(value) >= 4:
        _SECRETS.add(value)


def redact(text: str) -> str:
    for secret in sorted(_SECRETS, key=len, reverse=True):
        text = text.replace(secret, MASK)
    for pattern in _PATTERNS:
        text = pattern.sub(MASK, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "event": record.getMessage(),
            "correlation_id": current_correlation_id(),
            "version": __version__,
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info and record.exc_info[0] is not None:
            payload["error_type"] = record.exc_info[0].__name__
        return redact(json.dumps(payload, default=str, ensure_ascii=False))


def configure_logging(level: str = "INFO", stream: TextIO | None = None) -> logging.Logger:
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
    handler = logging.StreamHandler(stream if stream is not None else sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return logger


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)
