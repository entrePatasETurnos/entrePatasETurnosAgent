"""Health endpoint: status codes, paths, no request logging."""

from __future__ import annotations

import http.client
from collections.abc import Iterator

import pytest

from entrepataseturnos_agent.health import HealthServer


@pytest.fixture
def server() -> Iterator[HealthServer]:
    srv = HealthServer("127.0.0.1", 0)
    srv.start()
    yield srv
    srv.close()


def request(srv: HealthServer, path: str, method: str = "GET") -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=2)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def test_unavailable_until_ready(server: HealthServer) -> None:
    assert request(server, "/healthz") == (503, b'{"status":"unavailable"}')
    server.ready.set()
    assert request(server, "/healthz") == (200, b'{"status":"ok"}')
    server.ready.clear()
    assert request(server, "/healthz")[0] == 503


def test_query_string_ignored_and_head_supported(server: HealthServer) -> None:
    server.ready.set()
    assert request(server, "/healthz?probe=1")[0] == 200
    assert request(server, "/healthz", method="HEAD") == (200, b"")


def test_unknown_path_is_404(server: HealthServer) -> None:
    server.ready.set()
    assert request(server, "/")[0] == 404
    assert request(server, "/healthz/extra")[0] == 404


def test_requests_are_not_logged(server: HealthServer, capsys: pytest.CaptureFixture[str]) -> None:
    request(server, "/healthz")
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
