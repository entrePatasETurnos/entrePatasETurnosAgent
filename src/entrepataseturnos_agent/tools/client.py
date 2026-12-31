"""MCP client for the first-party server (contracts/mcp-client.md, research R7).

* One process-wide HTTP client; one MCP session per chat request, never reused across requests.
* Service authentication: ``Authorization: Bearer <MCP_TOKEN_FILE>``, the file read on **every**
  HTTP request (the kubelet rotates it). On ``401`` the file is re-read and the request resent
  once; a second ``401`` fails the call as ``McpUnauthorized``.
* The person's API token travels only in ``tools/call`` ``_meta`` — never in arguments, never in
  anything the model sees.
* ``X-Correlation-Id`` carries the chat request's correlation ID. Redirects are not followed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Generator, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import anyio
import httpx2 as httpx
import mcp_types as types
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from entrepataseturnos_agent.log import current_correlation_id, get_logger
from entrepataseturnos_agent.tools.registry import McpServerConfig
from entrepataseturnos_agent.web.auth import CallerIdentity

MAX_SERVICE_TOKEN_CHARS = 8192
CONNECT_TIMEOUT_SECONDS = 5.0


class McpUnavailable(Exception):
    """The MCP server could not be used (down, timeout, transport error, bad service token file)."""


class McpUnauthorized(McpUnavailable):
    """The MCP server refused the agent's service token twice."""


class McpTimeout(McpUnavailable):
    """A call did not finish within its timeout."""


@dataclass
class _CallState:
    """What the HTTP layer saw during the current session (read by the error mapping)."""

    unauthorized: bool = False
    http_error: bool = False
    token_unreadable: bool = False


_STATE: ContextVar[_CallState | None] = ContextVar("mcp_call_state", default=None)


def _state() -> _CallState:
    return _STATE.get() or _CallState()


class TokenFileAuth(httpx.Auth):
    """Reads the projected service-account token on every request; one re-read on ``401``."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> str | None:
        try:
            token = self.path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None
        if not token or len(token) > MAX_SERVICE_TOKEN_CHARS or any(c.isspace() for c in token):
            return None
        return token

    def _apply(self, request: httpx.Request) -> None:
        token = self.read()
        if token is None:
            _state().token_unreadable = True
            request.headers.pop("Authorization", None)
        else:
            request.headers["Authorization"] = f"Bearer {token}"

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        self._apply(request)
        response = yield request
        if response.status_code == 401:
            self._apply(request)  # the kubelet may have rotated it since
            response = yield request
            if response.status_code == 401:
                _state().unauthorized = True
        if response.status_code >= 400:
            _state().http_error = True


def build_http_client(token_file: Path) -> httpx.AsyncClient:
    async def add_correlation(request: httpx.Request) -> None:
        request.headers["X-Correlation-Id"] = current_correlation_id()

    return httpx.AsyncClient(
        auth=TokenFileAuth(token_file),
        follow_redirects=False,
        timeout=httpx.Timeout(30.0, connect=CONNECT_TIMEOUT_SECONDS),
        event_hooks={"request": [add_correlation]},
    )


@dataclass
class McpSession:
    raw: ClientSession
    instructions: str | None
    state: _CallState = field(repr=False)

    async def list_tools(self) -> list[types.Tool]:
        tools: list[types.Tool] = []
        cursor: str | None = None
        for _ in range(20):  # bounded pagination
            params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
            page = await self.raw.list_tools(params=params)
            tools.extend(page.tools)
            cursor = page.next_cursor
            if not cursor:
                break
        return tools


def _leaves(exc: BaseException) -> list[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        return [leaf for inner in exc.exceptions for leaf in _leaves(inner)]
    return [exc]


_TRANSPORT_ERRORS = (
    httpx.HTTPError,
    MCPError,
    OSError,
    anyio.ClosedResourceError,
    anyio.BrokenResourceError,
    anyio.EndOfStream,
)


def _mapped(exc: BaseException, state: _CallState) -> BaseException | None:
    """Our error for a failure that came out of the MCP transport, or None to re-raise as is."""
    leaves = _leaves(exc)
    for leaf in leaves:
        if isinstance(leaf, McpUnavailable):
            return leaf
    for leaf in leaves:
        # An error from the code running *inside* the session (e.g. the model provider) wins.
        if not isinstance(leaf, _TRANSPORT_ERRORS) and not isinstance(
            leaf, anyio.get_cancelled_exc_class()
        ):
            return leaf if isinstance(exc, BaseExceptionGroup) else None
    if state.unauthorized:
        return McpUnauthorized("the MCP server refused the service token")
    if any(isinstance(leaf, _TRANSPORT_ERRORS) for leaf in leaves):
        return McpUnavailable("the MCP server could not be reached")
    return None


class McpClient:
    def __init__(
        self,
        url: str,
        server: McpServerConfig,
        http_client: httpx.AsyncClient,
    ) -> None:
        self.url = url
        self.server = server
        self._http = http_client

    @asynccontextmanager
    async def session(self, timeout: float = CONNECT_TIMEOUT_SECONDS) -> AsyncIterator[McpSession]:
        state = _CallState()
        reset = _STATE.set(state)
        try:
            async with (
                streamable_http_client(self.url, http_client=self._http) as (read, write),
                ClientSession(read, write) as raw,
            ):
                try:
                    with anyio.fail_after(timeout):
                        result = await raw.initialize()
                except TimeoutError:
                    raise McpTimeout("initialize timed out") from None
                except MCPError:
                    raise (
                        McpUnauthorized("the MCP server refused the service token")
                        if state.unauthorized
                        else McpUnavailable("initialize failed")
                    ) from None
                yield McpSession(raw=raw, instructions=result.instructions, state=state)
        except BaseException as exc:
            mapped = _mapped(exc, state)
            if mapped is None or mapped is exc:
                raise
            # The original error is dropped below, so say here what it was (types and messages
            # only: no request data; JWT-shaped text is masked by the log redaction anyway).
            get_logger().warning(
                "mcp.transport_failed",
                extra={
                    "mapped_to": type(mapped).__name__,
                    "causes": [f"{type(e).__name__}: {e}"[:300] for e in _leaves(exc)],
                },
            )
            raise mapped from None
        finally:
            _STATE.reset(reset)

    async def call_tool(
        self,
        session: McpSession,
        name: str,
        arguments: Mapping[str, Any],
        identity: CallerIdentity,
        timeout: float,
    ) -> types.CallToolResult:
        state = session.state
        state.unauthorized = state.http_error = state.token_unreadable = False
        meta = cast(
            types.RequestParamsMeta,
            {self.server.credential_meta_key: identity.access_token.get_secret_value()},
        )
        try:
            with anyio.fail_after(timeout):
                return await session.raw.call_tool(
                    name, dict(arguments), read_timeout_seconds=timeout, meta=meta
                )
        except TimeoutError:
            raise McpTimeout(f"{name} timed out") from None
        except MCPError:
            if state.unauthorized:
                raise McpUnauthorized("the MCP server refused the service token") from None
            if state.http_error or state.token_unreadable:
                raise McpUnavailable("the MCP server failed the call") from None
            raise  # a protocol-level error about this call: the caller turns it into a tool error

    async def aclose(self) -> None:
        await self._http.aclose()
