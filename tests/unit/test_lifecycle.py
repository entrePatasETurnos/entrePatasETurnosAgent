"""Lifecycle state machine and exit codes (data-model.md, contracts/container-interface.md)."""

from __future__ import annotations

import io
import json
import os
import signal
import threading
import time
import urllib.error
import urllib.request

import pytest

from entrepataseturnos_agent import lifecycle
from entrepataseturnos_agent.config import ConfigError, Settings
from entrepataseturnos_agent.llm.port import ProviderAuthError, ProviderUnavailableError
from entrepataseturnos_agent.log import configure_logging

DECOY_KEY = "sk-decoy-lifecycle-0000000000"  # noqa: S105 - decoy test value


class FakeProvider:
    name = "openai"

    def __init__(self, outcome: Exception | None = None) -> None:
        self.outcome = outcome
        self.calls = 0

    def verify_credentials(self) -> None:
        self.calls += 1
        if self.outcome is not None:
            raise self.outcome


@pytest.fixture
def out() -> io.StringIO:
    buf = io.StringIO()
    configure_logging("DEBUG", stream=buf)
    return buf


def events(buf: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buf.getvalue().splitlines() if line]


def settings(verify: bool = True, port: int = 0) -> Settings:
    # Port 0: the OS picks a free port, so tests never clash with each other or a local agent.
    return Settings.model_validate(
        {"OPENAI_API_KEY": DECOY_KEY, "AGENT_VERIFY_CREDENTIALS": verify, "AGENT_PORT": port}
    )


def healthz_status(port: int) -> int:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as resp:  # noqa: S310
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        return exc.code


def wait_for_event(buf: io.StringIO, name: str, timeout: float = 5) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = [e for e in events(buf) if e["event"] == name]
        if found:
            return found[0]
        time.sleep(0.02)
    raise AssertionError(f"event {name} not logged within {timeout}s")


def run(
    provider: FakeProvider,
    cfg: Settings | Exception,
    stop: threading.Event | None = None,
) -> int:
    def loader() -> Settings:
        if isinstance(cfg, Exception):
            raise cfg
        return cfg

    event = stop or threading.Event()
    if stop is None:
        event.set()  # stop immediately once READY
    return lifecycle.run(
        load=loader, provider_factory=lambda _s: provider, stop_event=event, install_signals=False
    )


def test_happy_path_events_and_exit_zero(out: io.StringIO) -> None:
    assert run(FakeProvider(), settings()) == 0
    names = [e["event"] for e in events(out)]
    assert names == [
        "agent.starting",
        "http.listening",
        "provider.verifying",
        "agent.ready",
        "agent.stopping",
        "agent.stopped",
    ]
    assert DECOY_KEY not in out.getvalue()


def test_config_invalid_exits_2(out: io.StringIO) -> None:
    code = run(FakeProvider(), ConfigError(missing=["OPENAI_API_KEY"], invalid=[]))
    assert code == lifecycle.EXIT_CONFIG == 2
    err = events(out)[-1]
    assert err["event"] == "config.invalid"
    assert err["missing"] == ["OPENAI_API_KEY"]
    assert err["level"] == "ERROR"


def test_auth_failure_exits_3(out: io.StringIO) -> None:
    assert run(FakeProvider(ProviderAuthError("openai")), settings()) == 3
    last = events(out)[-1]
    assert last["event"] == "provider.auth_failed"
    assert last["provider"] == "openai"


def test_unavailable_exits_4(out: io.StringIO) -> None:
    assert run(FakeProvider(ProviderUnavailableError("openai", attempts=3)), settings()) == 4
    last = events(out)[-1]
    assert last["event"] == "provider.unavailable"
    assert last["attempts"] == 3


def test_verify_skipped(out: io.StringIO) -> None:
    provider = FakeProvider()
    assert run(provider, settings(verify=False)) == 0
    assert provider.calls == 0
    skipped = [e for e in events(out) if e["event"] == "provider.verify_skipped"]
    assert skipped and skipped[0]["level"] == "WARNING"


def test_unexpected_exception_exits_1_without_traceback(out: io.StringIO) -> None:
    assert run(FakeProvider(ValueError(f"leak {DECOY_KEY}")), settings()) == 1
    last = events(out)[-1]
    assert last["event"] == "agent.crashed"
    assert last["error_type"] == "ValueError"
    assert "Traceback" not in out.getvalue()
    assert DECOY_KEY not in out.getvalue()


def test_waits_until_stop_requested(out: io.StringIO) -> None:
    stop = threading.Event()
    result: list[int] = []
    t = threading.Thread(target=lambda: result.append(run(FakeProvider(), settings(), stop)))
    t.start()
    time.sleep(0.2)
    assert t.is_alive(), "agent must keep running while READY"
    stop.set()
    t.join(timeout=5)
    assert result == [0]


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_signal_triggers_graceful_stop(out: io.StringIO, signum: signal.Signals) -> None:
    previous = signal.getsignal(signum)
    timer = threading.Timer(0.2, os.kill, (os.getpid(), signum))
    timer.start()
    started = time.monotonic()
    code = lifecycle.run(
        load=settings, provider_factory=lambda _s: FakeProvider(), install_signals=True
    )
    elapsed = time.monotonic() - started
    assert code == 0
    assert elapsed < 10
    stopping = [e for e in events(out) if e["event"] == "agent.stopping"]
    assert stopping[0]["signal"] == signum.name
    assert signal.getsignal(signum) is previous, "previous handler must be restored"


def test_healthz_503_while_verifying_200_when_ready(out: io.StringIO) -> None:
    release = threading.Event()

    class SlowProvider(FakeProvider):
        def verify_credentials(self) -> None:
            release.wait(timeout=5)

    stop = threading.Event()
    result: list[int] = []
    t = threading.Thread(target=lambda: result.append(run(SlowProvider(), settings(), stop)))
    t.start()
    try:
        port = int(str(wait_for_event(out, "http.listening")["port"]))
        assert port > 0
        assert healthz_status(port) == 503, "not ready until credentials are verified"
        release.set()
        wait_for_event(out, "agent.ready")
        assert healthz_status(port) == 200
    finally:
        release.set()
        stop.set()
        t.join(timeout=5)
    assert result == [0]
    with pytest.raises(urllib.error.URLError):
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1)  # noqa: S310


def test_port_in_use_exits_1(out: io.StringIO) -> None:
    import socket

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        cfg = Settings.model_validate(
            {"OPENAI_API_KEY": DECOY_KEY, "AGENT_HOST": "127.0.0.1", "AGENT_PORT": port}
        )
        assert run(FakeProvider(), cfg) == lifecycle.EXIT_CRASH
    last = events(out)[-1]
    assert last["event"] == "http.bind_failed"
    assert last["port"] == port
