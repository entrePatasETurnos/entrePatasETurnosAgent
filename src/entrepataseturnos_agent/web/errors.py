"""The agent's one error shape (contracts/chat-api.md "Errors").

``{"error": {"code": ..., "message": ...}, "correlation_id": ...}`` as ``application/json``.
Codes are stable and machine-readable; messages are short, generic and never carry internals
(stack traces, paths, tokens, model output or system instructions).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from starlette.responses import JSONResponse

from entrepataseturnos_agent.log import current_correlation_id

ErrorCode = Literal[
    "invalid_request",
    "unauthorized",
    "not_found",
    "method_not_allowed",
    "not_acceptable",
    "payload_too_large",
    "busy",
    "rate_limited",
    "token_expired",
    "unavailable",
    "timeout",
    "internal",
]


@dataclass(frozen=True)
class ErrorSpec:
    status: int
    message: str
    headers: dict[str, str] = field(default_factory=dict)


ERRORS: dict[ErrorCode, ErrorSpec] = {
    "invalid_request": ErrorSpec(400, "The request body is not a valid chat request."),
    "unauthorized": ErrorSpec(
        401, "A valid sign-in token is required.", {"WWW-Authenticate": "Bearer"}
    ),
    "not_found": ErrorSpec(404, "Not found."),
    "method_not_allowed": ErrorSpec(405, "Method not allowed.", {"Allow": "POST"}),
    "not_acceptable": ErrorSpec(406, "Only application/json replies are available."),
    "payload_too_large": ErrorSpec(413, "The request body is too large."),
    "busy": ErrorSpec(
        503, "Too many conversations right now. Try again shortly.", {"Retry-After": "5"}
    ),
    # spec 004: sent only as WebSocket error events, never by POST /api/chat.
    "rate_limited": ErrorSpec(429, "Too many messages. Wait a moment."),
    "token_expired": ErrorSpec(401, "Your sign-in expired. Refresh it to continue."),
    "unavailable": ErrorSpec(
        503, "The assistant is temporarily unavailable. Try again later.", {"Retry-After": "30"}
    ),
    "timeout": ErrorSpec(503, "The answer took too long. Try again."),
    "internal": ErrorSpec(500, "Something went wrong."),
}


def error_body(code: ErrorCode, message: str | None = None) -> dict[str, str]:
    """The ``{"code", "message"}`` part, shared by HTTP replies and WebSocket error events."""
    return {"code": code, "message": message or ERRORS[code].message}


def error_response(code: ErrorCode, message: str | None = None) -> JSONResponse:
    spec = ERRORS[code]
    body = {"error": error_body(code, message), "correlation_id": current_correlation_id()}
    return JSONResponse(body, status_code=spec.status, headers=dict(spec.headers))
