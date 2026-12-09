"""uvicorn, adapted to the container contract (research R2).

* Signals: SIGTERM/SIGINT start a graceful drain. Unlike stock uvicorn, the signal is **not**
  re-raised after shutdown (that would end the process "killed by signal" instead of exit 0),
  and the previous handlers are restored.
* Draining: ``/healthz`` turns ``503`` as soon as the signal arrives; uvicorn stops accepting
  connections and lets in-flight requests finish for up to ``GRACEFUL_SHUTDOWN_SECONDS``.
* WebSockets (spec 004 research R1, R6): served by ``wsproto`` with frames capped at 64 KiB,
  no per-message compression, and keep-alive pings. uvicorn's own shutdown would close every
  socket at once (``1012``) and cut replies in progress, so the chat sockets are drained first:
  idle ones close now, running replies finish, all within the same 125 s budget as ``POST``.
* Bind failures surface as ``BindError`` (uvicorn would ``sys.exit(1)``).
* uvicorn's own loggers are silenced: stdout carries only the agent's JSON lines.
"""

from __future__ import annotations

import contextlib
import logging
import signal
import threading
import time
from collections.abc import Callable, Generator
from types import FrameType

import uvicorn
from starlette.types import ASGIApp

from entrepataseturnos_agent.web.app import ServingState
from entrepataseturnos_agent.web.ws import ConnectionHub

# 125 s drain + 5 s preStop fit the pod's terminationGracePeriodSeconds of 135 (deploy repo).
GRACEFUL_SHUTDOWN_SECONDS = 125
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)
WS_MAX_FRAME_BYTES = 64 * 1024
WS_PING_SECONDS = 30.0


class BindError(Exception):
    """The listener could not be opened (port in use, permission, bad address)."""


def silence_uvicorn_logging() -> None:
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi"):
        logger = logging.getLogger(name)
        logger.handlers = [logging.NullHandler()]
        logger.propagate = False
        logger.disabled = True


class AgentServer(uvicorn.Server):
    def __init__(
        self,
        app: ASGIApp,
        *,
        host: str,
        port: int,
        state: ServingState,
        install_signals: bool = True,
        graceful_shutdown_seconds: int = GRACEFUL_SHUTDOWN_SECONDS,
        on_started: Callable[[int], None] | None = None,
        on_stopping: Callable[[str | None], None] | None = None,
        hub: ConnectionHub | None = None,
        ws_ping_interval: float = WS_PING_SECONDS,
    ) -> None:
        silence_uvicorn_logging()
        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            http="h11",
            lifespan="off",
            access_log=False,
            log_config=None,
            server_header=False,
            date_header=False,
            proxy_headers=False,
            timeout_graceful_shutdown=graceful_shutdown_seconds,
            ws="wsproto",
            ws_max_size=WS_MAX_FRAME_BYTES,
            # Never compress: tokens would share a context with attacker-influenced text.
            ws_per_message_deflate=False,
            ws_ping_interval=ws_ping_interval,
            ws_ping_timeout=ws_ping_interval,
        )
        super().__init__(config)
        self.state = state
        self.install_signals = install_signals
        self.received_signal: str | None = None
        self.bound_port: int | None = None
        self._on_started = on_started
        self._on_stopping = on_stopping
        self.hub = hub
        self._graceful_seconds = graceful_shutdown_seconds

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:
        if not self.install_signals or threading.current_thread() is not threading.main_thread():
            yield
            return
        previous = {sig: signal.signal(sig, self.handle_exit) for sig in STOP_SIGNALS}
        try:
            yield
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
        # Deliberately no re-raise of the captured signal (see module docstring).

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        if self.should_exit and sig == signal.SIGINT:
            self.force_exit = True  # a second Ctrl-C while draining forces the exit (as uvicorn)
            return
        if self.received_signal is None:
            self.received_signal = signal.Signals(sig).name
        self.request_stop()

    def request_stop(self) -> None:
        """Begin draining: ``/healthz`` → 503, then uvicorn's graceful shutdown."""
        self.state.draining = True
        self.should_exit = True

    async def startup(self, sockets: list[object] | None = None) -> None:  # type: ignore[override]
        try:
            await super().startup(sockets=sockets)  # type: ignore[arg-type]
        except SystemExit:
            raise BindError(f"could not listen on port {self.config.port}") from None
        listeners = [s for server in getattr(self, "servers", []) for s in server.sockets]
        if listeners:
            self.bound_port = int(listeners[0].getsockname()[1])
        if self._on_started is not None and self.bound_port is not None:
            self._on_started(self.bound_port)

    async def shutdown(self, sockets: list[object] | None = None) -> None:  # type: ignore[override]
        self.state.draining = True
        if self._on_stopping is not None:
            self._on_stopping(self.received_signal)
        started = time.monotonic()
        for server in getattr(self, "servers", []):
            server.close()  # no new connections, HTTP or WebSocket
        if self.hub is not None:
            await self.hub.drain(started + self._graceful_seconds)
        left = self._graceful_seconds - (time.monotonic() - started)
        self.config.timeout_graceful_shutdown = max(1, int(left))
        await super().shutdown(sockets=sockets)  # type: ignore[arg-type]
