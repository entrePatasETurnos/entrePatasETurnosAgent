"""A stand-in for entrePatasETurnosMCP, built with the same SDK (``mcp==2.3.0``).

Tools carry the **real names and annotations** of the server's contract (spec 004
contracts/mcp-tools.md). Every HTTP request and every tool call is recorded, including the
``_meta`` token, ``Authorization`` and ``X-Correlation-Id``. Served over Streamable HTTP by
uvicorn on an ephemeral port in a background thread.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, cast

import mcp_types as types
import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Message, Receive, Scope, Send

META_KEY = "br.com.entrepataseturnos/api-token"
STUB_INSTRUCTIONS = "STUB PATU INSTRUCTIONS: be brief."

RO = types.ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)
DESTRUCTIVE = types.ToolAnnotations(read_only_hint=False, destructive_hint=True)
WRITE = types.ToolAnnotations(read_only_hint=False, destructive_hint=False)


@dataclass
class ToolCallRecord:
    name: str
    arguments: dict[str, Any]
    meta_token: str | None
    authorization: str | None
    correlation_id: str | None


@dataclass
class HttpRecord:
    method: str
    rpc_method: str | None
    authorization: str | None
    correlation_id: str | None
    status: int = 0


@dataclass
class StubMcp:
    instructions: str | None = STUB_INSTRUCTIONS
    annotations: dict[str, types.ToolAnnotations] = field(default_factory=dict)
    tool_delay: float = 0.0
    calls: list[ToolCallRecord] = field(default_factory=list)
    http: list[HttpRecord] = field(default_factory=list)
    # None: accept any service token. Otherwise only these values (others get 401).
    accepted_tokens: set[str] | None = None
    # name -> callable(arguments) returning the tool's result (overrides the default)
    results: dict[str, Callable[[dict[str, Any]], Any]] = field(default_factory=dict)
    # called each time the stub answers 401 (e.g. to "rotate" the token file meanwhile)
    on_unauthorized: Callable[[], None] | None = None
    url: str = ""

    def rpc_count(self, method: str) -> int:
        return sum(1 for r in self.http if r.rpc_method == method)

    # --- server ---------------------------------------------------------------------------

    def _record(self, name: str, ctx: Context[Any, Any], arguments: dict[str, Any]) -> Any:
        request = ctx.request_context.request
        headers = getattr(request, "headers", {})
        meta = ctx.request_context.meta or {}
        self.calls.append(
            ToolCallRecord(
                name=name,
                arguments=arguments,
                meta_token=cast("str | None", meta.get(META_KEY)),
                authorization=headers.get("authorization"),
                correlation_id=headers.get("x-correlation-id"),
            )
        )
        if self.tool_delay:
            time.sleep(self.tool_delay)  # runs in the stub's own thread/loop
        override = self.results.get(name)
        return override(arguments) if override else None

    def build(self) -> ASGIApp:
        mcp = MCPServer(name="patu", instructions=self.instructions)

        def notes(name: str, default: types.ToolAnnotations) -> types.ToolAnnotations:
            return self.annotations.get(name, default)

        @mcp.tool(name="stays_free_dates", annotations=notes("stays_free_dates", RO))
        def stays_free_dates(ctx: Context[Any, Any], start: str, end: str) -> Any:
            """Free dates for an overnight stay between two dates (anyone)."""
            got = self._record("stays_free_dates", ctx, {"start": start, "end": end})
            return got if got is not None else {"free": ["2027-01-05", "2027-01-06"]}

        @mcp.tool(name="stays_list_mine", annotations=notes("stays_list_mine", RO))
        def stays_list_mine(ctx: Context[Any, Any], page: int = 0, size: int = 20) -> Any:
            """The signed-in person's stays (owner or administrator)."""
            got = self._record("stays_list_mine", ctx, {"page": page, "size": size})
            return got if got is not None else {"items": [], "page": page}

        @mcp.tool(name="profile_me", annotations=notes("profile_me", RO))
        def profile_me(ctx: Context[Any, Any]) -> Any:
            """The signed-in person's profile (anyone)."""
            got = self._record("profile_me", ctx, {})
            return got if got is not None else {"id": 42, "name": "Ana"}

        @mcp.tool(name="pets_get", annotations=notes("pets_get", RO))
        def pets_get(ctx: Context[Any, Any], id: int) -> Any:
            """One pet (owner or administrator)."""
            got = self._record("pets_get", ctx, {"id": id})
            return got if got is not None else {"id": id, "name": "Rex"}

        @mcp.tool(name="pets_list_all", annotations=notes("pets_list_all", RO))
        def pets_list_all(ctx: Context[Any, Any]) -> Any:
            """All of the signed-in person's pets (owner or administrator)."""
            got = self._record("pets_list_all", ctx, {})
            dog = {"id": 1, "name": "Rex", "species": "DOG", "size": "LARGE", "coat": None}
            return got if got is not None else {"items": [dog]}

        @mcp.tool(name="stays_cancel", annotations=notes("stays_cancel", DESTRUCTIVE))
        def stays_cancel(ctx: Context[Any, Any], id: int) -> Any:
            """Cancel a stay (owner or administrator)."""
            return self._record("stays_cancel", ctx, {"id": id}) or {"cancelled": id}

        @mcp.tool(name="pets_photo_get", annotations=notes("pets_photo_get", RO))
        def pets_photo_get(ctx: Context[Any, Any], id: int) -> types.CallToolResult:
            """A pet's photo (owner or administrator)."""
            self._record("pets_photo_get", ctx, {"id": id})
            return types.CallToolResult(
                content=[types.ImageContent(type="image", data="AAAA", mime_type="image/png")]
            )

        @mcp.tool(name="hello")
        def hello(ctx: Context[Any, Any], name: str) -> str:
            """Greet someone."""
            self._record("hello", ctx, {"name": name})
            return f"Olá, {name}!"

        app = mcp.streamable_http_app(
            streamable_http_path="/mcp",
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
        return self._gate(app)

    def _gate(self, app: ASGIApp) -> ASGIApp:
        """Records each HTTP request and enforces ``accepted_tokens``."""

        async def gate(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await app(scope, receive, send)
                return
            headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
            body = b""
            more = True
            while more:
                message = await receive()
                body += message.get("body", b"")
                more = message.get("more_body", False)
            rpc_method = None
            try:
                parsed = json.loads(body) if body else None
                if isinstance(parsed, dict):
                    rpc_method = parsed.get("method")
            except ValueError:
                pass
            record = HttpRecord(
                method=scope["method"],
                rpc_method=rpc_method,
                authorization=headers.get("authorization"),
                correlation_id=headers.get("x-correlation-id"),
            )
            self.http.append(record)
            token = (record.authorization or "").removeprefix("Bearer ")
            if self.accepted_tokens is not None and token not in self.accepted_tokens:
                record.status = 401
                if self.on_unauthorized is not None:
                    self.on_unauthorized()
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [(b"content-type", b"application/json")],
                    }
                )
                await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
                return

            sent = False

            async def replay() -> Message:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            async def send_status(message: Message) -> None:
                if message["type"] == "http.response.start":
                    record.status = message["status"]
                await send(message)

            await app(scope, replay, send_status)

        return gate


@contextmanager
def serve(stub: StubMcp) -> Iterator[StubMcp]:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(
        stub.build(), log_config=None, access_log=False, lifespan="on", log_level="warning"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("MCP stub did not start")
        time.sleep(0.01)
    stub.url = f"http://127.0.0.1:{port}/mcp"
    try:
        yield stub
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
