"""Minimal HTTP health endpoint for orchestrator probes (contracts/container-interface.md).

``GET /healthz`` answers 200 while the agent is READY and 503 otherwise (still verifying
credentials, or stopping). Standard library only: no extra dependency, no request logging,
no request body parsing.
"""

from __future__ import annotations

import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

HEALTH_PATH = "/healthz"


class _Handler(BaseHTTPRequestHandler):
    server: _HealthServer
    server_version = "agent"
    sys_version = ""

    def do_GET(self) -> None:
        self._respond(send_body=True)

    def do_HEAD(self) -> None:
        self._respond(send_body=False)

    def _respond(self, *, send_body: bool) -> None:
        if self.path.split("?", 1)[0] != HEALTH_PATH:
            status, body = HTTPStatus.NOT_FOUND, b'{"status":"not_found"}'
        elif self.server.ready.is_set():
            status, body = HTTPStatus.OK, b'{"status":"ok"}'
        else:
            status, body = HTTPStatus.SERVICE_UNAVAILABLE, b'{"status":"unavailable"}'
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        # Probes hit this every few seconds; keep stdout to the JSON lifecycle events only.
        return


class _HealthServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], ready: threading.Event) -> None:
        self.ready = ready
        super().__init__(address, _Handler)


class HealthServer:
    """Serves ``/healthz`` on a background thread; ``ready`` decides 200 vs 503."""

    def __init__(self, host: str, port: int) -> None:
        self.ready = threading.Event()
        self._server = _HealthServer((host, port), self.ready)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="health-server",
            daemon=True,
        )

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self.ready.clear()
        if self._thread.is_alive():
            self._server.shutdown()
        self._server.server_close()
