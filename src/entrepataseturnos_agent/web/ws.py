"""The chat WebSocket on ``/api/chat`` (spec 004, contracts/chat-websocket.md).

One ``ChatConnection`` per socket: the first frame must authenticate (the token never travels
in the URL), then ``chat`` frames are answered as a stream of events by the same ``ChatService``
that serves ``POST /api/chat``. At most one reply runs per connection; ``stop`` cancels it.

Inside a connection (research R7):

* the **reader** parses frames strictly and applies the per-connection rules;
* the **writer** is the only task that sends; it drains a bounded queue, so a slow client
  slows the reply down instead of growing memory;
* the **timers** close silent (unauthenticated) and idle connections;
* a running reply is its own task, in its own cancel scope.

``ConnectionHub`` caps open connections and drains them on shutdown (research R6).
Logs carry the connection ID, a pseudonym and counters: never tokens, text or tool payloads.
"""

from __future__ import annotations

import json
import math
import re
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import anyio
from anyio.abc import TaskGroup
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.websockets import WebSocket

from entrepataseturnos_agent.chat.service import ChatService, ChatStats, Finish
from entrepataseturnos_agent.llm.port import ProviderError
from entrepataseturnos_agent.log import get_logger, new_request_correlation_id
from entrepataseturnos_agent.tools.client import McpUnavailable
from entrepataseturnos_agent.web.auth import (
    LEEWAY_SECONDS,
    MAX_TOKEN_CHARS,
    AuthError,
    CallerIdentity,
    JwtVerifier,
)
from entrepataseturnos_agent.web.errors import ErrorCode, error_body
from entrepataseturnos_agent.web.schemas import ChatLimits, ChatRequest, parse_chat_request

# --- close codes (contracts/chat-websocket.md "Close codes", research R9) ----------------------

CLOSE_NORMAL = 1000
CLOSE_UNSUPPORTED = 1003  # binary frame
CLOSE_POLICY = 1008  # repeated invalid frames
CLOSE_TOO_BIG = 1009  # enforced by uvicorn (ws_max_size)
CLOSE_RESTART = 1012  # the agent is restarting: reconnect
CLOSE_TRY_LATER = 1013  # too many connections
CLOSE_UNAUTHORIZED = 4401  # sign in again
CLOSE_IDLE = 4408  # reconnect on the person's next action

DEFAULT_ORIGINS = frozenset({"https://www.entrepataseturnos.com"})
INVALID_FRAMES_PER_MINUTE = 5
WINDOW_SECONDS = 60.0
OUTBOX_SIZE = 64
CLOSE_SEND_SECONDS = 5.0
BUSY_RETRY_SECONDS = 5
UNAVAILABLE_RETRY_SECONDS = 30


@dataclass(frozen=True)
class WsSettings:
    """Per-connection rules (data-model.md §6). Clocks are injectable for tests."""

    allowed_origins: frozenset[str] = DEFAULT_ORIGINS
    auth_timeout_seconds: float = 10.0
    idle_timeout_seconds: float = 900.0
    max_connections: int = 64
    messages_per_minute: int = 30
    invalid_frames_per_minute: int = INVALID_FRAMES_PER_MINUTE
    tick_seconds: float = 0.25
    clock: Callable[[], float] = time.monotonic  # timers and rate windows
    wall: Callable[[], float] = time.time  # token expiry (``exp`` is Unix time)


# --- client frames (data-model.md §1) -----------------------------------------------------------

_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_JWT_SHAPE = r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$"


class FrameError(Exception):
    """A frame that is not valid JSON, has an unknown type, or breaks a field rule."""

    def __init__(self, frame_id: str | None = None) -> None:
        super().__init__("invalid frame")
        self.frame_id = frame_id


class AuthFrame(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    type: Literal["auth"]
    token: str = Field(max_length=MAX_TOKEN_CHARS, pattern=_JWT_SHAPE, repr=False)


class StopFrame(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    type: Literal["stop"]
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


@dataclass(frozen=True)
class ChatFrame:
    id: str
    request: ChatRequest


ClientFrame = AuthFrame | ChatFrame | StopFrame


def parse_client_frame(text: str, limits: ChatLimits) -> ClientFrame:
    try:
        data = json.loads(text)
    except ValueError:
        raise FrameError() from None
    if not isinstance(data, dict):
        raise FrameError()
    kind = data.get("type")
    try:
        if kind == "auth":
            return AuthFrame.model_validate(data)
        if kind == "stop":
            return StopFrame.model_validate(data)
        if kind == "chat":
            body = {k: v for k, v in data.items() if k not in ("type", "id")}
            frame_id = data.get("id")
            if not isinstance(frame_id, str) or not _ID.fullmatch(frame_id):
                raise FrameError()
            try:
                return ChatFrame(frame_id, parse_chat_request(body, limits))
            except ValidationError:
                raise FrameError(frame_id) from None
    except ValidationError:
        raise FrameError() from None
    raise FrameError()


# --- server events (data-model.md §2) -----------------------------------------------------------

Event = dict[str, Any]
ReplyFinish = Finish | Literal["cancelled"]


def ready_event(expires_at: float) -> Event:
    return {"type": "ready", "expires_at": int(expires_at)}


def ack_event(frame_id: str, correlation_id: str) -> Event:
    return {"type": "ack", "id": frame_id, "correlation_id": correlation_id}


def activity_event(frame_id: str, kind: str, label: str) -> Event:
    return {"type": "activity", "id": frame_id, "kind": kind, "label": label}


def delta_event(frame_id: str, text: str) -> Event:
    return {"type": "delta", "id": frame_id, "text": text}


def done_event(frame_id: str, correlation_id: str, finish: ReplyFinish) -> Event:
    return {"type": "done", "id": frame_id, "correlation_id": correlation_id, "finish": finish}


def error_event(
    code: ErrorCode,
    *,
    frame_id: str | None = None,
    correlation_id: str | None = None,
    retry_after: int | None = None,
) -> Event:
    event: Event = {"type": "error"}
    if frame_id is not None:
        event["id"] = frame_id
    if correlation_id is not None:
        event["correlation_id"] = correlation_id
    event["error"] = error_body(code)
    if retry_after is not None:
        event["retry_after"] = retry_after
    return event


# --- connections --------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Close:
    code: int
    reason: str


@dataclass
class _Reply:
    id: str
    scope: anyio.CancelScope = field(default_factory=anyio.CancelScope)
    stats: ChatStats = field(default_factory=ChatStats)
    correlation_id: str = ""
    cancel_reason: Literal["stop", "shutdown"] | None = None


class _Sink:
    """Turns the engine's deltas and tool activity into events for one message."""

    def __init__(self, conn: ChatConnection, frame_id: str) -> None:
        self._conn = conn
        self._id = frame_id

    async def delta(self, text: str) -> None:
        await self._conn.send(delta_event(self._id, text))

    async def activity(self, kind: str, label: str) -> None:
        await self._conn.send(activity_event(self._id, kind, label))


class ConnectionHub:
    """Every open chat connection: the cap on their number, and the drain on shutdown."""

    def __init__(self, max_connections: int = 64) -> None:
        self.max_connections = max_connections
        self.connections: set[ChatConnection] = set()
        self.draining = False

    def admit(self, conn: ChatConnection) -> Literal["ok", "busy", "draining"]:
        if self.draining:
            return "draining"
        if len(self.connections) >= self.max_connections:
            return "busy"
        self.connections.add(conn)
        return "ok"

    def remove(self, conn: ChatConnection) -> None:
        self.connections.discard(conn)

    async def drain(self, deadline: float, clock: Callable[[], float] = time.monotonic) -> None:
        """Research R6: idle connections close now; running replies finish, then close.

        At ``deadline`` the replies still running are cancelled (``error timeout``) and closed.
        """
        self.draining = True
        for conn in list(self.connections):
            await conn.begin_drain()
        while self.connections and clock() < deadline:
            await anyio.sleep(0.05)
        for conn in list(self.connections):
            conn.cut_short()
        with anyio.move_on_after(CLOSE_SEND_SECONDS):
            while self.connections:
                await anyio.sleep(0.05)


class ChatConnection:
    def __init__(
        self,
        websocket: WebSocket,
        *,
        hub: ConnectionHub,
        chat: ChatService | None,
        verifier: JwtVerifier,
        limits: ChatLimits,
        settings: WsSettings,
        slots: anyio.Semaphore,
    ) -> None:
        self.ws = websocket
        self.hub = hub
        self.chat = chat
        self.verifier = verifier
        self.limits = limits
        self.settings = settings
        self.slots = slots
        self.connection_id = secrets.token_hex(8)
        self.state: Literal["awaiting_auth", "open", "closed"] = "awaiting_auth"
        self.identity: CallerIdentity | None = None
        self.reply: _Reply | None = None
        self.close_after_reply = False
        self.close_code: int | None = None
        self.close_reason = ""
        self.messages = 0
        self._closing = False
        self._opened_at = settings.clock()
        self._last_chat_at = self._opened_at
        self._chat_times: deque[float] = deque()
        self._invalid_times: deque[float] = deque()
        self._outbox_tx, self._outbox_rx = anyio.create_memory_object_stream[Event | _Close](
            OUTBOX_SIZE
        )
        self._tg: TaskGroup | None = None
        self._log = get_logger()
        self._started = time.monotonic()

    # --- lifecycle -------------------------------------------------------------------------

    async def serve(self) -> None:
        """Run until either side closes. The socket is already accepted."""
        self._log.info("ws.opened", extra={"connection_id": self.connection_id})
        try:
            async with anyio.create_task_group() as tg:
                self._tg = tg
                tg.start_soon(self._writer)
                tg.start_soon(self._timers)
                await self._reader()
                if not self._closing:  # the client went away: stop everything now
                    tg.cancel_scope.cancel()
        finally:
            self.state = "closed"
            self.hub.remove(self)
            self._outbox_tx.close()
            self._log.info(
                "ws.closed",
                extra={
                    "connection_id": self.connection_id,
                    "close_code": self.close_code,
                    "reason": self.close_reason,
                    "duration_ms": int((time.monotonic() - self._started) * 1000),
                    "messages": self.messages,
                    "user": self.identity.pseudonym if self.identity else None,
                },
            )

    async def send(self, event: Event) -> None:
        if not self._closing:
            await self._outbox_tx.send(event)

    async def close(self, code: int, reason: str) -> None:
        """Ask the writer to close after the events already queued."""
        if self._closing:
            return
        self._closing = True
        self.close_code = code
        self.close_reason = reason
        await self._outbox_tx.send(_Close(code, reason))

    async def begin_drain(self) -> None:
        self.close_after_reply = True
        if self.reply is None:
            await self.close(CLOSE_RESTART, "restarting")

    def cut_short(self) -> None:
        """The drain budget is spent: cancel the running reply (it then closes the socket)."""
        if self.reply is not None:
            self.reply.cancel_reason = "shutdown"
            self.reply.scope.cancel()
        elif self._tg is not None and not self._closing:
            self._tg.cancel_scope.cancel()

    async def _writer(self) -> None:
        try:
            async for item in self._outbox_rx:
                if isinstance(item, _Close):
                    with anyio.move_on_after(CLOSE_SEND_SECONDS):
                        await self.ws.close(item.code, item.reason)
                    break
                await self.ws.send_text(json.dumps(item, ensure_ascii=False))
        except Exception:  # the client is gone: nothing more can be sent
            self.close_reason = self.close_reason or "send_failed"
        if self._tg is not None:
            self._tg.cancel_scope.cancel()

    async def _timers(self) -> None:
        while True:
            await anyio.sleep(self.settings.tick_seconds)
            now = self.settings.clock()
            if self.state == "awaiting_auth":
                if now - self._opened_at >= self.settings.auth_timeout_seconds:
                    await self._reject_auth("timeout")
                    return
            elif (
                self.reply is None
                and now - self._last_chat_at >= self.settings.idle_timeout_seconds
            ):
                await self.close(CLOSE_IDLE, "idle")
                return

    async def _reader(self) -> None:
        while not self._closing:
            message = await self.ws.receive()
            if message["type"] == "websocket.disconnect":
                self.close_code = message.get("code", 1005)
                self.close_reason = "client"
                return
            text = message.get("text")
            if text is None:
                await self.close(CLOSE_UNSUPPORTED, "binary frames are not supported")
                return
            await self._handle(text)

    # --- frames ----------------------------------------------------------------------------

    async def _handle(self, text: str) -> None:
        try:
            frame = parse_client_frame(text, self.limits)
        except FrameError as exc:
            if self.state == "awaiting_auth":
                await self._reject_auth("not_auth_frame")
            else:
                await self._invalid_frame(exc.frame_id)
            return
        if self.state == "awaiting_auth":
            if isinstance(frame, AuthFrame):
                await self._authenticate(frame)
            else:
                await self._reject_auth("not_auth_frame")
        elif isinstance(frame, AuthFrame):
            await self._refresh(frame)
        elif isinstance(frame, StopFrame):
            self._stop(frame.id)
        else:
            await self._chat(frame)

    async def _reject_auth(self, reason: str) -> None:
        self._log.info(
            "ws.auth_rejected", extra={"connection_id": self.connection_id, "reason": reason}
        )
        await self.send(error_event("unauthorized"))
        await self.close(CLOSE_UNAUTHORIZED, "unauthorized")

    async def _authenticate(self, frame: AuthFrame) -> None:
        try:
            identity = self.verifier.verify(frame.token)
        except AuthError as exc:
            await self._reject_auth(exc.reason)
            return
        self.identity = identity
        self.state = "open"
        self._last_chat_at = self.settings.clock()
        self._log.info(
            "ws.authenticated",
            extra={"connection_id": self.connection_id, "user": identity.pseudonym},
        )
        await self.send(ready_event(identity.expires_at))

    async def _refresh(self, frame: AuthFrame) -> None:
        if self.identity is None:  # pragma: no cover - only called once authenticated
            return
        try:
            identity = self.verifier.verify(frame.token)
        except AuthError as exc:
            await self._reject_auth(exc.reason)
            return
        if identity.subject != self.identity.subject:
            await self._reject_auth("different_subject")
            return
        self.identity = identity
        self._log.info(
            "ws.authenticated",
            extra={"connection_id": self.connection_id, "user": identity.pseudonym},
        )
        await self.send(ready_event(identity.expires_at))

    async def _invalid_frame(self, frame_id: str | None) -> None:
        now = self.settings.clock()
        _prune(self._invalid_times, now)
        self._invalid_times.append(now)
        if len(self._invalid_times) > self.settings.invalid_frames_per_minute:
            await self.close(CLOSE_POLICY, "too many invalid frames")
            return
        await self.send(error_event("invalid_request", frame_id=frame_id))

    def _stop(self, frame_id: str) -> None:
        reply = self.reply
        if reply is not None and reply.id == frame_id and reply.cancel_reason is None:
            reply.cancel_reason = "stop"
            reply.scope.cancel()

    async def _chat(self, frame: ChatFrame) -> None:
        identity = self.identity
        if identity is None or self._tg is None:  # pragma: no cover - authenticated, serving
            return
        now = self.settings.clock()
        _prune(self._chat_times, now)
        if len(self._chat_times) >= self.settings.messages_per_minute:
            retry = max(1, math.ceil(self._chat_times[0] + WINDOW_SECONDS - now))
            await self.send(error_event("rate_limited", frame_id=frame.id, retry_after=retry))
            return
        self._chat_times.append(now)
        self._last_chat_at = now
        if self.settings.wall() > identity.expires_at + LEEWAY_SECONDS:
            await self.send(error_event("token_expired", frame_id=frame.id))
            return
        if self.reply is not None or self.close_after_reply:
            await self.send(error_event("busy", frame_id=frame.id))
            return
        if self.chat is None:
            await self.send(
                error_event("unavailable", frame_id=frame.id, retry_after=UNAVAILABLE_RETRY_SECONDS)
            )
            return
        try:
            self.slots.acquire_nowait()
        except anyio.WouldBlock:
            await self.send(error_event("busy", frame_id=frame.id, retry_after=BUSY_RETRY_SECONDS))
            return
        self.messages += 1
        self.reply = _Reply(frame.id)
        self._tg.start_soon(self._run_reply, self.chat, frame, identity, self.reply)

    # --- one reply -------------------------------------------------------------------------

    async def _run_reply(
        self, chat: ChatService, frame: ChatFrame, identity: CallerIdentity, reply: _Reply
    ) -> None:
        # The task's own context: this correlation ID is on every log line and MCP call of
        # this message only (log.py ContextVar).
        reply.correlation_id = new_request_correlation_id()
        started = time.monotonic()
        final: Event | None = None
        try:
            with reply.scope:
                await self.send(ack_event(frame.id, reply.correlation_id))
                final = await self._answer(chat, frame, identity, reply, started)
            if reply.scope.cancelled_caught:
                if reply.cancel_reason == "shutdown":
                    final = self._failed(frame.id, reply, "timeout", started)
                else:
                    final = done_event(frame.id, reply.correlation_id, "cancelled")
                    self._finished("chat.cancelled", reply, started, reason="stop")
            if final is not None:
                await self.send(final)
        except anyio.get_cancelled_exc_class():
            self._finished("chat.cancelled", reply, started, reason="disconnect")
            raise
        finally:
            self.slots.release()
            self.reply = None
        if self.close_after_reply:
            await self.close(CLOSE_RESTART, "restarting")

    async def _answer(
        self,
        chat: ChatService,
        frame: ChatFrame,
        identity: CallerIdentity,
        reply: _Reply,
        started: float,
    ) -> Event:
        try:
            outcome = await chat.answer(
                frame.request, identity, reply.stats, sink=_Sink(self, frame.id)
            )
        except TimeoutError:
            return self._failed(frame.id, reply, "timeout", started)
        except (McpUnavailable, ProviderError) as exc:
            self._log.warning("chat.dependency_failed", extra={"error_type": type(exc).__name__})
            return self._failed(frame.id, reply, "unavailable", started)
        except Exception:
            self._log.exception("chat.crashed")
            return self._failed(frame.id, reply, "internal", started)
        self._finished("chat.completed", reply, started, finish=outcome.finish)
        return done_event(frame.id, reply.correlation_id, outcome.finish)

    def _failed(self, frame_id: str, reply: _Reply, code: ErrorCode, started: float) -> Event:
        self._finished("chat.failed", reply, started, error_code=code)
        retry = UNAVAILABLE_RETRY_SECONDS if code == "unavailable" else None
        return error_event(
            code, frame_id=frame_id, correlation_id=reply.correlation_id, retry_after=retry
        )

    def _finished(self, event: str, reply: _Reply, started: float, **fields: object) -> None:
        self._log.info(
            event,
            extra={
                "transport": "ws",
                "connection_id": self.connection_id,
                **fields,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "model_calls": reply.stats.model_calls,
                "tool_calls": reply.stats.tool_calls,
                "user": self.identity.pseudonym if self.identity else None,
            },
        )


def _prune(times: deque[float], now: float) -> None:
    while times and times[0] <= now - WINDOW_SECONDS:
        times.popleft()


def origin_allowed(origin: str | None, allowed: frozenset[str]) -> bool:
    """Exact match of the handshake's ``Origin`` (scheme, host, port; case-insensitive)."""
    return origin is not None and origin.strip().lower() in allowed
