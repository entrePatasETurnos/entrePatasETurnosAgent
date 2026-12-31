"""Lifecycle state machine and exit codes.

See data-model.md §8 and contracts/container-interface-changes.md (spec 003).
"""

from __future__ import annotations

import io
import json
import os
import signal
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from entrepataseturnos_agent import lifecycle
from entrepataseturnos_agent.config import ConfigError, Settings
from entrepataseturnos_agent.log import configure_logging
from tests.support import make_settings, sign

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")


@pytest.fixture
def out() -> io.StringIO:
    buf = io.StringIO()
    configure_logging("DEBUG", stream=buf)
    return buf


def events(buf: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buf.getvalue().splitlines() if line]


def names(buf: io.StringIO) -> list[str]:
    return [str(e["event"]) for e in events(buf)]


def settings(tmp_path: Path, **overrides: object) -> Settings:
    # Port 0: the OS picks a free port, so tests never clash with each other or a local agent.
    return make_settings(tmp_path, AGENT_HOST="127.0.0.1", AGENT_PORT=0, **overrides)


def wait_for_event(buf: io.StringIO, name: str, timeout: float = 10) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = [e for e in events(buf) if e["event"] == name]
        if found:
            return found[0]
        time.sleep(0.02)
    raise AssertionError(f"event {name} not logged within {timeout}s: {names(buf)}")


def healthz(port: int) -> int:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as resp:  # noqa: S310
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        return exc.code


def run(cfg: Settings | Exception, stop: threading.Event | None = None) -> int:
    def loader() -> Settings:
        if isinstance(cfg, Exception):
            raise cfg
        return cfg

    return lifecycle.run(
        load=loader,
        stop_event=stop or threading.Event(),
        install_signals=False,
    )


def run_in_thread(cfg: Settings) -> tuple[threading.Thread, threading.Event, list[int]]:
    stop = threading.Event()
    result: list[int] = []
    t = threading.Thread(target=lambda: result.append(run(cfg, stop)), daemon=True)
    t.start()
    return t, stop, result


def test_happy_path_events_healthz_and_exit_zero(out: io.StringIO, tmp_path: Path) -> None:
    t, stop, result = run_in_thread(settings(tmp_path))
    port = int(str(wait_for_event(out, "http.listening")["port"]))
    wait_for_event(out, "agent.ready")
    assert port > 0
    assert healthz(port) == 200
    stop.set()
    t.join(timeout=10)
    assert result == [0]
    assert names(out) == [
        "agent.starting",
        "http.listening",
        "agent.ready",
        "agent.stopping",
        "agent.stopped",
    ]


def test_config_invalid_exits_2(out: io.StringIO) -> None:
    code = run(ConfigError(missing=["MCP_URL"], invalid=[]))
    assert code == lifecycle.EXIT_CONFIG == 2
    err = events(out)[-1]
    assert err["event"] == "config.invalid"
    assert err["missing"] == ["MCP_URL"]
    assert err["level"] == "ERROR"


def test_unexpected_exception_exits_1_without_traceback(out: io.StringIO) -> None:
    leak = "sk-decoy-lifecycle-0000000000"
    assert run(ValueError(f"leak {leak}")) == 1
    last = events(out)[-1]
    assert last["event"] == "agent.crashed"
    assert last["error_type"] == "ValueError"
    assert "Traceback" not in out.getvalue()
    assert leak not in out.getvalue()


def test_port_in_use_exits_1(out: io.StringIO, tmp_path: Path) -> None:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        cfg = make_settings(tmp_path, AGENT_HOST="127.0.0.1", AGENT_PORT=port)
        assert run(cfg) == lifecycle.EXIT_CRASH
    last = events(out)[-1]
    assert last["event"] == "http.bind_failed"
    assert last["port"] == port


def test_ready_even_when_mcp_is_unreachable(out: io.StringIO, tmp_path: Path) -> None:
    # MCP_URL points to a closed port: the agent never contacts MCP to start (FR-019).
    t, stop, result = run_in_thread(settings(tmp_path, MCP_URL="http://127.0.0.1:9/mcp"))
    port = int(str(wait_for_event(out, "http.listening")["port"]))
    wait_for_event(out, "agent.ready")
    assert healthz(port) == 200
    stop.set()
    t.join(timeout=10)
    assert result == [0]


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_signal_triggers_graceful_stop_and_exit_zero(
    out: io.StringIO, tmp_path: Path, signum: signal.Signals
) -> None:
    previous = signal.getsignal(signum)
    cfg = settings(tmp_path)

    def send_when_ready() -> None:
        wait_for_event(out, "agent.ready")
        os.kill(os.getpid(), signum)

    threading.Thread(target=send_when_ready, daemon=True).start()
    started = time.monotonic()
    code = lifecycle.run(load=lambda: cfg)
    assert code == 0, "exit 0, never re-raised as a kill by signal"
    assert time.monotonic() - started < 10
    stopping = [e for e in events(out) if e["event"] == "agent.stopping"]
    assert stopping[0]["signal"] == signum.name
    assert names(out)[-1] == "agent.stopped"
    assert signal.getsignal(signum) is previous, "previous handler must be restored"


def test_websocket_handshake_and_frame_limit_on_the_real_server(
    out: io.StringIO, tmp_path: Path
) -> None:
    """Spec 004 T021: uvicorn serves the chat WebSocket (wsproto) and caps frames at 64 KiB."""
    from tests.web.ws_raw_client import RawWs, Rejected

    t, stop, result = run_in_thread(settings(tmp_path))
    port = int(str(wait_for_event(out, "http.listening")["port"]))
    try:
        with pytest.raises(Rejected) as refused:
            RawWs(port, origin="https://evil.example")
        assert refused.value.status == 403

        ws = RawWs(port)
        ws.send_json({"type": "auth", "token": sign()})
        assert ws.recv()["type"] == "ready"
        ws.send_text("x" * (70 * 1024))
        code, _ = ws.expect_close()
        assert code == 1009
        ws.close()
    finally:
        stop.set()
        t.join(timeout=10)
    assert result == [0]
