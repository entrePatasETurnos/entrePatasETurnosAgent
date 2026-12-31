"""Agent lifecycle: STARTING → SERVING → DRAINING → STOPPED (data-model.md §8).

Exit codes and log events are a public contract (contracts/container-interface.md):
the settings are checked *before* the listener opens, then uvicorn serves the Starlette app
until SIGTERM/SIGINT (or ``stop_event`` in tests), drains the replies in progress for up to
125 s, and the process exits 0.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable

from entrepataseturnos_agent.chat.service import ChatService
from entrepataseturnos_agent.config import ConfigError, Settings, load_settings
from entrepataseturnos_agent.llm.openai_adapter import OpenAIProvider
from entrepataseturnos_agent.log import get_logger, register_secret
from entrepataseturnos_agent.tools.catalog import ToolCatalog
from entrepataseturnos_agent.tools.client import McpClient, build_http_client
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from entrepataseturnos_agent.tools.toolbox import Toolbox
from entrepataseturnos_agent.web.app import AppDeps, ServingState, create_app
from entrepataseturnos_agent.web.auth import JwtVerifier
from entrepataseturnos_agent.web.schemas import ChatLimits
from entrepataseturnos_agent.web.server import GRACEFUL_SHUTDOWN_SECONDS, AgentServer, BindError
from entrepataseturnos_agent.web.ws import ConnectionHub, WsSettings

EXIT_OK = 0
EXIT_CRASH = 1
EXIT_CONFIG = 2


def run(
    *,
    load: Callable[[], Settings] = load_settings,
    stop_event: threading.Event | None = None,
    install_signals: bool = True,
    graceful_shutdown_seconds: int = GRACEFUL_SHUTDOWN_SECONDS,
) -> int:
    log = get_logger()
    try:
        log.info("agent.starting")
        try:
            settings = load()
        except ConfigError as exc:
            log.error("config.invalid", extra={"missing": exc.missing, "invalid": exc.invalid})
            return EXIT_CONFIG

        register_secret(settings.openai_api_key.get_secret_value())  # masked in every log line
        log.setLevel(settings.log_level)

        state = ServingState()
        verifier = JwtVerifier(settings.jwt_public_key, settings.auth_jwt_issuer)
        # Built here but never contacted before the first chat: the agent starts and stays
        # ready while the MCP server is down (FR-019).
        mcp = McpClient(
            settings.mcp_url, ENTREPATAS_MCP, build_http_client(settings.mcp_token_file)
        )
        tools = Toolbox(
            mcp,
            ToolCatalog(mcp),
            timeout_seconds=settings.tool_timeout_seconds,
            result_max_bytes=settings.tool_result_max_bytes,
        )
        # Not contacted before the first chat either.
        llm = OpenAIProvider(settings.openai_api_key, model=settings.llm_model)
        chat = ChatService(tools, llm, deadline_seconds=settings.request_deadline_seconds)
        # spec 004: the chat WebSocket; the hub is shared with the server for the drain.
        hub = ConnectionHub(settings.ws_max_connections)
        ws = WsSettings(
            allowed_origins=settings.ws_origins,
            auth_timeout_seconds=settings.ws_auth_timeout_seconds,
            idle_timeout_seconds=settings.ws_idle_timeout_seconds,
            max_connections=settings.ws_max_connections,
            messages_per_minute=settings.ws_messages_per_minute,
        )
        app = create_app(
            AppDeps(
                state=state,
                verifier=verifier,
                chat=chat,
                limits=ChatLimits(settings.max_message_chars, settings.max_history_turns),
                max_concurrent_chats=settings.max_concurrent_chats,
                ws=ws,
                hub=hub,
            )
        )

        def on_started(port: int) -> None:
            log.info("http.listening", extra={"port": port})
            log.info("agent.ready")

        def on_stopping(signal_name: str | None) -> None:
            log.info("agent.stopping", extra={"signal": signal_name})

        server = AgentServer(
            app,
            host=settings.http_host,
            port=settings.http_port,
            state=state,
            install_signals=install_signals,
            graceful_shutdown_seconds=graceful_shutdown_seconds,
            on_started=on_started,
            on_stopping=on_stopping,
            hub=hub,
            ws_ping_interval=settings.ws_ping_interval_seconds,
        )
        try:
            asyncio.run(_serve(server, stop_event, closers=[mcp.aclose, llm.aclose]))
        except BindError:
            log.error("http.bind_failed", extra={"port": settings.http_port})
            return EXIT_CRASH
        log.info("agent.stopped")
        return EXIT_OK
    except Exception:
        # Logged as event + error_type only: no traceback, no exception message.
        log.exception("agent.crashed")
        return EXIT_CRASH


async def _serve(
    server: AgentServer,
    stop_event: threading.Event | None,
    closers: list[Callable[[], Awaitable[None]]] | None = None,
) -> None:
    watcher: asyncio.Task[None] | None = None
    if stop_event is not None:

        async def watch() -> None:
            while not stop_event.is_set() and not server.should_exit:
                await asyncio.sleep(0.05)
            server.request_stop()

        watcher = asyncio.create_task(watch())
    try:
        await server.serve()
    finally:
        if watcher is not None:
            watcher.cancel()
        # After the drain: close the HTTP client s of the MCP server and the model.
        for close in closers or []:
            try:
                await close()
            except Exception:  # noqa: S110  # nosec B110 - best effort at shutdown
                pass
