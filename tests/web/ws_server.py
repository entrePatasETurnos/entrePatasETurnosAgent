"""Run the real ``AgentServer`` (uvicorn + wsproto) on an ephemeral port in a thread."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from entrepataseturnos_agent.web.server import AgentServer
from tests.web.ws_support import WsHarness


@dataclass
class Running:
    server: AgentServer
    thread: threading.Thread
    port: int

    def stop(self) -> None:
        """What SIGTERM does: start the drain."""
        self.server.request_stop()

    def join(self, timeout: float = 30) -> None:
        self.thread.join(timeout)
        assert not self.thread.is_alive(), "the server did not stop"


@contextmanager
def running(
    harness: WsHarness, *, ping_interval: float = 30.0, graceful_seconds: int = 125
) -> Iterator[Running]:
    server = AgentServer(
        harness.app,
        host="127.0.0.1",
        port=0,
        state=harness.state,
        install_signals=False,
        graceful_shutdown_seconds=graceful_seconds,
        hub=harness.hub,
        ws_ping_interval=ping_interval,
    )
    thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while server.bound_port is None:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("the agent server did not start")
        time.sleep(0.01)
    run = Running(server, thread, server.bound_port)
    try:
        yield run
    finally:
        if thread.is_alive():
            server.force_exit = True
            server.should_exit = True
            thread.join(10)
