"""The agent's HTTP surface (contracts/chat-api.md): ``POST /api/chat`` and ``GET|HEAD /healthz``.

Plain HTTP/1.1 behind ingress-nginx, which owns TLS, CORS, rate limits and the edge body limit.
Every response carries ``X-Correlation-Id``; every error uses the one JSON shape of ``errors.py``.
"""

from __future__ import annotations

from dataclasses import dataclass

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from entrepataseturnos_agent.log import get_logger, new_request_correlation_id
from entrepataseturnos_agent.web.auth import AuthError, CallerIdentity, JwtVerifier, parse_bearer
from entrepataseturnos_agent.web.errors import error_response

CHAT_PATH = "/api/chat"
HEALTH_PATH = "/healthz"


@dataclass
class ServingState:
    """Process-wide serving state read by ``/healthz`` (data-model.md §8)."""

    draining: bool = False


@dataclass
class AppDeps:
    state: ServingState
    verifier: JwtVerifier


class CorrelationMiddleware:
    """Gives every request its own correlation ID and returns it as ``X-Correlation-Id``."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        correlation_id = new_request_correlation_id()

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-correlation-id", correlation_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_id)


def create_app(deps: AppDeps) -> Starlette:
    log = get_logger()

    async def healthz(request: Request) -> Response:
        # Never touches the model provider or the MCP server (FR-023). Not logged.
        if deps.state.draining:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok"})

    def authenticate(request: Request) -> CallerIdentity:
        # Step 1 of contracts/chat-api.md "Processing order": before the body is read.
        token = parse_bearer(request.headers.getlist("authorization"))
        return deps.verifier.verify(token)

    async def chat(request: Request) -> Response:
        try:
            try:
                authenticate(request)
            except AuthError as exc:
                log.info("auth.rejected", extra={"reason": exc.reason})
                return error_response("unauthorized")
            return error_response("unavailable")  # placeholder until the chat flow is wired
        except Exception:
            log.exception("chat.failed", extra={"status": 500, "error_code": "internal"})
            return error_response("internal")

    async def http_error(request: Request, exc: Exception) -> Response:
        status = exc.status_code if isinstance(exc, HTTPException) else 500
        if status == 405:
            response = error_response("method_not_allowed")
            if request.url.path == HEALTH_PATH:
                response.headers["Allow"] = "GET, HEAD"
            return response
        if status == 404:
            return error_response("not_found")
        return error_response("internal")

    app = Starlette(
        routes=[
            Route(HEALTH_PATH, healthz, methods=["GET", "HEAD"]),
            Route(CHAT_PATH, chat, methods=["POST"]),
        ],
        exception_handlers={HTTPException: http_error},
    )
    app.add_middleware(CorrelationMiddleware)
    return app
