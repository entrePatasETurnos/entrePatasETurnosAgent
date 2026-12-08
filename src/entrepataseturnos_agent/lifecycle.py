"""Agent lifecycle: STARTING → VERIFYING → SERVING → DRAINING → STOPPED (data-model.md §8).

Exit codes and log events are a public contract (contracts/container-interface.md):
credentials and the model are verified *before* the listener opens, then uvicorn serves the
Starlette app until SIGTERM/SIGINT (or ``stop_event`` in tests), drains in-flight requests for
up to 125 s, and the process exits 0.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable

from entrepataseturnos_agent.config import ConfigError, Settings, load_settings
from entrepataseturnos_agent.llm import create_provider
from entrepataseturnos_agent.llm.port import (
    LLMProvider,
    ProviderAuthError,
    ProviderUnavailableError,
)
from entrepataseturnos_agent.log import get_logger, register_secret
from entrepataseturnos_agent.web.app import AppDeps, ServingState, create_app
from entrepataseturnos_agent.web.auth import JwtVerifier
from entrepataseturnos_agent.web.server import AgentServer, BindError

EXIT_OK = 0
EXIT_CRASH = 1
EXIT_CONFIG = 2
EXIT_AUTH = 3
EXIT_UNAVAILABLE = 4


def run(
    *,
    load: Callable[[], Settings] = load_settings,
    provider_factory: Callable[[Settings], LLMProvider] = create_provider,
    stop_event: threading.Event | None = None,
    install_signals: bool = True,
) -> int:
    log = get_logger()
    try:
        log.info("agent.starting")
        try:
            settings = load()
        except ConfigError as exc:
            log.error("config.invalid", extra={"missing": exc.missing, "invalid": exc.invalid})
            return EXIT_CONFIG

        for key in (settings.openai_api_key, settings.anthropic_api_key):
            register_secret(key.get_secret_value() if key else None)
        log.setLevel(settings.log_level)

        provider = provider_factory(settings)
        fields = {"provider": provider.name}
        if settings.verify_credentials:
            log.info("provider.verifying", extra=fields)
            try:
                provider.verify_credentials()
            except ProviderAuthError:
                log.error("provider.auth_failed", extra=fields)
                return EXIT_AUTH
            except ProviderUnavailableError as exc:
                log.error("provider.unavailable", extra={**fields, "attempts": exc.attempts})
                return EXIT_UNAVAILABLE
        else:
            log.warning("provider.verify_skipped", extra=fields)

        state = ServingState()
        verifier = JwtVerifier(settings.jwt_public_key, settings.auth_jwt_issuer)
        app = create_app(AppDeps(state=state, verifier=verifier))

        def on_started(port: int) -> None:
            log.info("http.listening", extra={"port": port})
            log.info("agent.ready", extra=fields)

        def on_stopping(signal_name: str | None) -> None:
            log.info("agent.stopping", extra={"signal": signal_name})

        server = AgentServer(
            app,
            host=settings.http_host,
            port=settings.http_port,
            state=state,
            install_signals=install_signals,
            on_started=on_started,
            on_stopping=on_stopping,
        )
        try:
            asyncio.run(_serve(server, stop_event))
        except BindError:
            log.error("http.bind_failed", extra={"port": settings.http_port})
            return EXIT_CRASH
        log.info("agent.stopped")
        return EXIT_OK
    except Exception:
        # Logged as event + error_type only: no traceback, no exception message.
        log.exception("agent.crashed")
        return EXIT_CRASH


async def _serve(server: AgentServer, stop_event: threading.Event | None) -> None:
    if stop_event is None:
        await server.serve()
        return

    async def watch() -> None:
        while not stop_event.is_set() and not server.should_exit:
            await asyncio.sleep(0.05)
        server.request_stop()

    watcher = asyncio.create_task(watch())
    try:
        await server.serve()
    finally:
        watcher.cancel()
