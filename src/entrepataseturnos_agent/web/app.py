"""The agent's surface: the chat WebSocket on ``/api/chat`` and ``GET|HEAD /healthz``.

Plain HTTP/1.1 behind ingress-nginx, which owns TLS, CORS, rate limits and the edge body limit.
Every HTTP response carries ``X-Correlation-Id``; every error uses the JSON shape of ``errors.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import anyio
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocket

from entrepataseturnos_agent.chat.port import ChatCore
from entrepataseturnos_agent.log import get_logger, new_request_correlation_id
from entrepataseturnos_agent.web.auth import JwtVerifier
from entrepataseturnos_agent.web.errors import error_response
from entrepataseturnos_agent.web.schemas import ChatLimits
from entrepataseturnos_agent.web.ws import (
    BUSY_RETRY_SECONDS,
    CLOSE_RESTART,
    CLOSE_TRY_LATER,
    ChatConnection,
    ConnectionHub,
    WsSettings,
    error_event,
    origin_allowed,
)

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
    chat: ChatCore | None = None
    limits: ChatLimits = field(default_factory=ChatLimits)
    max_concurrent_chats: int = 16
    ws: WsSettings = field(default_factory=WsSettings)
    hub: ConnectionHub = field(default_factory=ConnectionHub)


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
    slots = anyio.Semaphore(deps.max_concurrent_chats)

    async def healthz(request: Request) -> Response:
        # Never touches the model provider or the MCP server (FR-023). Not logged.
        if deps.state.draining:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok"})

    async def chat_socket(websocket: WebSocket) -> None:
        """Spec 004: the Origin check happens before accepting (refused = HTTP 403)."""
        if not origin_allowed(websocket.headers.get("origin"), deps.ws.allowed_origins):
            log.info("ws.refused", extra={"reason": "origin"})
            await websocket.close()
            return
        conn = ChatConnection(
            websocket,
            hub=deps.hub,
            chat=deps.chat,
            verifier=deps.verifier,
            limits=deps.limits,
            settings=deps.ws,
            slots=slots,
        )
        admitted = deps.hub.admit(conn)
        try:
            await websocket.accept()
            if admitted == "draining":
                log.info("ws.refused", extra={"reason": "draining"})
                await websocket.close(CLOSE_RESTART, "restarting")
                return
            if admitted == "busy":
                log.info("ws.refused", extra={"reason": "busy"})
                await websocket.send_json(error_event("busy", retry_after=BUSY_RETRY_SECONDS))
                await websocket.close(CLOSE_TRY_LATER, "busy")
                return
            await conn.serve()
        finally:
            deps.hub.remove(conn)

    async def http_error(request: Request, exc: Exception) -> Response:
        status = exc.status_code if isinstance(exc, HTTPException) else 500
        if status == 405:
            return error_response("method_not_allowed")
        if status == 404:
            return error_response("not_found")
        return error_response("internal")

    app = Starlette(
        routes=[
            Route(HEALTH_PATH, healthz, methods=["GET", "HEAD"]),
            WebSocketRoute(CHAT_PATH, chat_socket),
        ],
        exception_handlers={HTTPException: http_error},
    )
    app.add_middleware(CorrelationMiddleware)
    return app
