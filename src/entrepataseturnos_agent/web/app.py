"""The agent's HTTP surface (contracts/chat-api.md): ``POST /api/chat`` and ``GET|HEAD /healthz``,
plus the chat WebSocket on the same ``/api/chat`` (spec 004, contracts/chat-websocket.md).

Plain HTTP/1.1 behind ingress-nginx, which owns TLS, CORS, rate limits and the edge body limit.
Every response carries ``X-Correlation-Id``; every error uses the one JSON shape of ``errors.py``.

Processing order of a chat (contract): authenticate → negotiate → read and validate the body →
admit → run.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

import anyio
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocket

from entrepataseturnos_agent.chat.service import ChatService, ChatStats
from entrepataseturnos_agent.llm.port import ProviderError
from entrepataseturnos_agent.log import (
    current_correlation_id,
    get_logger,
    new_request_correlation_id,
)
from entrepataseturnos_agent.tools.client import McpUnavailable
from entrepataseturnos_agent.web.auth import AuthError, CallerIdentity, JwtVerifier, parse_bearer
from entrepataseturnos_agent.web.errors import ErrorCode, error_response
from entrepataseturnos_agent.web.schemas import (
    ChatLimits,
    ChatReply,
    ReplyMessage,
    parse_chat_request,
)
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
MAX_BODY_BYTES = 64 * 1024
DISCONNECT_POLL_SECONDS = 0.5


@dataclass
class ServingState:
    """Process-wide serving state read by ``/healthz`` (data-model.md §8)."""

    draining: bool = False


@dataclass
class AppDeps:
    state: ServingState
    verifier: JwtVerifier
    chat: ChatService | None = None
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


class _Rejected(Exception):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code: ErrorCode = code


def accepts_only_event_stream(accept: str | None) -> bool:
    """True when every media range the client accepts (q > 0) is ``text/event-stream``."""
    if not accept or not accept.strip():
        return False
    accepted: list[str] = []
    for part in accept.split(","):
        pieces = [p.strip() for p in part.split(";")]
        media = pieces[0].lower()
        if not media:
            continue
        q = 1.0
        for param in pieces[1:]:
            name, _, value = param.partition("=")
            if name.strip().lower() == "q":
                try:
                    q = float(value)
                except ValueError:
                    q = 0.0
        if q > 0:
            accepted.append(media)
    return bool(accepted) and all(m == "text/event-stream" for m in accepted)


async def _read_body(request: Request) -> bytes:
    length = request.headers.get("content-length")
    if length is not None and length.isdigit() and int(length) > MAX_BODY_BYTES:
        raise _Rejected("payload_too_large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise _Rejected("payload_too_large")
        chunks.append(chunk)
    return b"".join(chunks)


def _is_json(content_type: str | None) -> bool:
    if content_type is None:
        return True
    media = content_type.split(";")[0].strip().lower()
    return media == "application/json" or (
        media.startswith("application/") and media.endswith("+json")
    )


def create_app(deps: AppDeps) -> Starlette:
    log = get_logger()
    slots = anyio.Semaphore(deps.max_concurrent_chats)

    async def healthz(request: Request) -> Response:
        # Never touches the model provider or the MCP server (FR-023). Not logged.
        if deps.state.draining:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok"})

    def authenticate(request: Request) -> CallerIdentity:
        # Step 1 of contracts/chat-api.md "Processing order": before the body is read.
        token = parse_bearer(request.headers.getlist("authorization"))
        return deps.verifier.verify(token)

    async def run_until_disconnected(
        request: Request,
        chat: ChatService,
        identity: CallerIdentity,
        stats: ChatStats,
        body: object,
    ) -> Response | None:
        """Run the conversation; cancel it if the client goes away (None = abandoned)."""
        outcome = None
        try:
            async with anyio.create_task_group() as tg:

                async def watch() -> None:
                    while True:
                        await anyio.sleep(DISCONNECT_POLL_SECONDS)
                        if await request.is_disconnected():
                            tg.cancel_scope.cancel()
                            return

                tg.start_soon(watch)
                outcome = await chat.answer(body, identity, stats)  # type: ignore[arg-type]
                tg.cancel_scope.cancel()
        except BaseExceptionGroup as group:
            # anyio wraps the conversation's own error; surface it for the error mapping.
            leaves = group.exceptions
            if len(leaves) == 1 and isinstance(leaves[0], Exception):
                raise leaves[0] from None
            raise
        if outcome is None:
            return None
        stats.finish = outcome.finish
        reply = ChatReply(
            reply=ReplyMessage(text=outcome.text),
            finish=outcome.finish,
            correlation_id=current_correlation_id(),
        )
        return JSONResponse(reply.model_dump(mode="json"))

    async def chat(request: Request) -> Response:
        started = time.monotonic()
        identity: CallerIdentity | None = None
        stats = ChatStats()

        def finished(event: str, status: int, **fields: object) -> None:
            log.info(
                event,
                extra={
                    "status": status,
                    **fields,
                    "latency_ms": int((time.monotonic() - started) * 1000),
                    "model_calls": stats.model_calls,
                    "tool_calls": stats.tool_calls,
                    "user": identity.pseudonym if identity else None,
                },
            )

        def failed(code: ErrorCode) -> Response:
            response = error_response(code)
            finished("chat.failed", response.status_code, error_code=code)
            return response

        try:
            try:
                identity = authenticate(request)
            except AuthError as exc:
                log.info("auth.rejected", extra={"reason": exc.reason})
                return error_response("unauthorized")
            if accepts_only_event_stream(request.headers.get("accept")):
                # TODO-1 (spec Follow-ups, specs/003-api-chat-endpoint/spec.md): streaming.
                # A future version answers text/event-stream here instead of 406.
                return failed("not_acceptable")
            try:
                if not _is_json(request.headers.get("content-type")):
                    raise _Rejected("invalid_request")
                raw = await _read_body(request)
                try:
                    data = json.loads(raw)
                except ValueError:
                    raise _Rejected("invalid_request") from None
                body = parse_chat_request(data, deps.limits)
            except ValidationError:
                return failed("invalid_request")
            except _Rejected as rejected:
                return failed(rejected.code)
            if deps.chat is None:
                return failed("unavailable")
            try:
                slots.acquire_nowait()
            except anyio.WouldBlock:
                return failed("busy")
            try:
                response = await run_until_disconnected(request, deps.chat, identity, stats, body)
            except TimeoutError:
                return failed("timeout")
            except (McpUnavailable, ProviderError) as exc:
                log.warning("chat.dependency_failed", extra={"error_type": type(exc).__name__})
                return failed("unavailable")
            finally:
                slots.release()
            if response is None:
                finished("chat.abandoned", 499)
                return Response(status_code=499)
            finished("chat.completed", 200, finish=stats.finish)
            return response
        except Exception:
            log.exception("chat.crashed")
            return failed("internal")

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
            WebSocketRoute(CHAT_PATH, chat_socket),
        ],
        exception_handlers={HTTPException: http_error},
    )
    app.add_middleware(CorrelationMiddleware)
    return app
