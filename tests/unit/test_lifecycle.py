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
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import anyio
import httpx2 as httpx
import pytest

from entrepataseturnos_agent import lifecycle
from entrepataseturnos_agent.config import ConfigError, Settings
from entrepataseturnos_agent.llm.port import (
    ExchangeItem,
    ModelTurn,
    ProviderAuthError,
    ProviderModelError,
    ProviderUnavailableError,
    StreamItem,
    ToolSpec,
)
from entrepataseturnos_agent.log import configure_logging
from tests.fakes import FakeModel
from tests.support import DECOY_OPENAI, make_settings, sign

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")


class FakeProvider:
    name = "openai"

    def __init__(self, outcome: Exception | None = None) -> None:
        self.outcome = outcome
        self.calls = 0

    def verify_credentials(self) -> None:
        self.calls += 1
        if self.outcome is not None:
            raise self.outcome

    async def complete(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> ModelTurn:  # pragma: no cover
        raise AssertionError("not used by lifecycle tests")

    def stream(
        self,
        system: str,
        exchange: Sequence[ExchangeItem],
        tools: Sequence[ToolSpec],
        *,
        max_output_tokens: int,
        timeout: float,
    ) -> AsyncIterator[StreamItem]:  # pragma: no cover
        raise AssertionError("not used by lifecycle tests")


@pytest.fixture
def out() -> io.StringIO:
    buf = io.StringIO()
    configure_logging("DEBUG", stream=buf)
    return buf


def events(buf: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buf.getvalue().splitlines() if line]


def names(buf: io.StringIO) -> list[str]:
    return [str(e["event"]) for e in events(buf)]


def settings(tmp_path: Path, verify: bool = True, **overrides: object) -> Settings:
    # Port 0: the OS picks a free port, so tests never clash with each other or a local agent.
    return make_settings(
        tmp_path, AGENT_VERIFY_CREDENTIALS=verify, AGENT_HOST="127.0.0.1", AGENT_PORT=0, **overrides
    )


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


def run(
    provider: FakeProvider, cfg: Settings | Exception, stop: threading.Event | None = None
) -> int:
    def loader() -> Settings:
        if isinstance(cfg, Exception):
            raise cfg
        return cfg

    return lifecycle.run(
        load=loader,
        provider_factory=lambda _s: provider,
        stop_event=stop or threading.Event(),
        install_signals=False,
    )


def run_in_thread(
    provider: FakeProvider, cfg: Settings
) -> tuple[threading.Thread, threading.Event, list[int]]:
    stop = threading.Event()
    result: list[int] = []
    t = threading.Thread(target=lambda: result.append(run(provider, cfg, stop)), daemon=True)
    t.start()
    return t, stop, result


def test_happy_path_events_healthz_and_exit_zero(out: io.StringIO, tmp_path: Path) -> None:
    t, stop, result = run_in_thread(FakeProvider(), settings(tmp_path))
    port = int(str(wait_for_event(out, "http.listening")["port"]))
    wait_for_event(out, "agent.ready")
    assert port > 0
    assert healthz(port) == 200
    stop.set()
    t.join(timeout=10)
    assert result == [0]
    assert names(out) == [
        "agent.starting",
        "provider.verifying",
        "http.listening",
        "agent.ready",
        "agent.stopping",
        "agent.stopped",
    ]
    assert DECOY_OPENAI not in out.getvalue()


def test_config_invalid_exits_2(out: io.StringIO) -> None:
    code = run(FakeProvider(), ConfigError(missing=["OPENAI_API_KEY"], invalid=[]))
    assert code == lifecycle.EXIT_CONFIG == 2
    err = events(out)[-1]
    assert err["event"] == "config.invalid"
    assert err["missing"] == ["OPENAI_API_KEY"]
    assert err["level"] == "ERROR"


def test_auth_failure_exits_3(out: io.StringIO, tmp_path: Path) -> None:
    assert run(FakeProvider(ProviderAuthError("openai")), settings(tmp_path)) == 3
    last = events(out)[-1]
    assert last["event"] == "provider.auth_failed"
    assert last["provider"] == "openai"


def test_unknown_model_is_a_config_error(out: io.StringIO, tmp_path: Path) -> None:
    assert run(FakeProvider(ProviderModelError("openai")), settings(tmp_path)) == 2
    last = events(out)[-1]
    assert last["event"] == "config.invalid"
    assert last["invalid"] == ["LLM_MODEL"]
    assert last["missing"] == []


def test_unavailable_exits_4(out: io.StringIO, tmp_path: Path) -> None:
    code = run(FakeProvider(ProviderUnavailableError("openai", attempts=3)), settings(tmp_path))
    assert code == 4
    last = events(out)[-1]
    assert last["event"] == "provider.unavailable"
    assert last["attempts"] == 3


def test_verify_skipped(out: io.StringIO, tmp_path: Path) -> None:
    provider = FakeProvider()
    t, stop, result = run_in_thread(provider, settings(tmp_path, verify=False))
    wait_for_event(out, "agent.ready")
    stop.set()
    t.join(timeout=10)
    assert result == [0]
    assert provider.calls == 0
    skipped = [e for e in events(out) if e["event"] == "provider.verify_skipped"]
    assert skipped and skipped[0]["level"] == "WARNING"


def test_unexpected_exception_exits_1_without_traceback(out: io.StringIO, tmp_path: Path) -> None:
    leak = "sk-decoy-lifecycle-0000000000"
    assert run(FakeProvider(ValueError(f"leak {leak}")), settings(tmp_path)) == 1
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
        assert run(FakeProvider(), cfg) == lifecycle.EXIT_CRASH
    last = events(out)[-1]
    assert last["event"] == "http.bind_failed"
    assert last["port"] == port


def test_ready_even_when_mcp_is_unreachable(out: io.StringIO, tmp_path: Path) -> None:
    # MCP_URL points to a closed port: the agent never contacts MCP to start (FR-019).
    t, stop, result = run_in_thread(
        FakeProvider(), settings(tmp_path, MCP_URL="http://127.0.0.1:9/mcp")
    )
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
    code = lifecycle.run(load=lambda: cfg, provider_factory=lambda _s: FakeProvider())
    assert code == 0, "exit 0, never re-raised as a kill by signal"
    assert time.monotonic() - started < 10
    stopping = [e for e in events(out) if e["event"] == "agent.stopping"]
    assert stopping[0]["signal"] == signum.name
    assert names(out)[-1] == "agent.stopped"
    assert signal.getsignal(signum) is previous, "previous handler must be restored"


# --- draining with a chat in flight (User Story 5, T046) ----------------------------------------


def _slow_model(seconds: float) -> FakeModel:
    async def slow(*_: object) -> ModelTurn:
        await anyio.sleep(seconds)
        return ModelTurn(text="Resposta completa.")

    return FakeModel(respond=slow)


def _start_chat(port: int, outcome: list[object]) -> threading.Thread:
    def go() -> None:
        try:
            resp = httpx.post(
                f"http://127.0.0.1:{port}/api/chat",
                json={"message": "oi"},
                headers={"Authorization": f"Bearer {sign()}"},
                timeout=30,
            )
            outcome.append(resp)
        except httpx.HTTPError as exc:
            outcome.append(exc)

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread


def _run_agent(
    model: FakeModel, cfg: Settings, **kwargs: object
) -> tuple[threading.Thread, threading.Event, list[int]]:
    stop = threading.Event()
    result: list[int] = []

    def go() -> None:
        result.append(
            lifecycle.run(
                load=lambda: cfg,
                provider_factory=lambda _s: model,
                stop_event=stop,
                install_signals=False,
                **kwargs,  # type: ignore[arg-type]
            )
        )

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread, stop, result


def test_drain_lets_the_chat_in_flight_finish(out: io.StringIO, tmp_path: Path) -> None:
    model = _slow_model(2.0)
    agent, stop, result = _run_agent(model, settings(tmp_path))
    port = int(str(wait_for_event(out, "http.listening")["port"]))
    outcome: list[object] = []
    chat = _start_chat(port, outcome)
    deadline = time.monotonic() + 5
    while not model.calls and time.monotonic() < deadline:
        time.sleep(0.02)
    assert model.calls, "the chat reached the model"

    stop.set()  # what SIGTERM does: drain
    wait_for_event(out, "agent.stopping")
    try:
        status = healthz(port)
    except OSError:
        status = 0  # listener already closed: also "not ready"
    assert status in (0, 503)

    chat.join(timeout=10)
    agent.join(timeout=10)
    assert isinstance(outcome[0], httpx.Response), outcome
    assert outcome[0].status_code == 200
    assert outcome[0].json()["reply"]["text"] == "Resposta completa."
    assert result == [0]
    seen = names(out)
    assert seen.index("chat.completed") < seen.index("agent.stopped")
    assert seen[-1] == "agent.stopped"


def test_drain_timeout_cuts_a_long_chat_and_still_exits_zero(
    out: io.StringIO, tmp_path: Path
) -> None:
    model = _slow_model(20.0)
    agent, stop, result = _run_agent(model, settings(tmp_path), graceful_shutdown_seconds=1)
    port = int(str(wait_for_event(out, "http.listening")["port"]))
    outcome: list[object] = []
    chat = _start_chat(port, outcome)
    deadline = time.monotonic() + 5
    while not model.calls and time.monotonic() < deadline:
        time.sleep(0.02)
    started = time.monotonic()
    stop.set()
    agent.join(timeout=10)
    chat.join(timeout=10)
    assert result == [0]
    assert time.monotonic() - started < 5
    assert not (isinstance(outcome[0], httpx.Response) and outcome[0].status_code == 200)
    assert names(out)[-1] == "agent.stopped"


def test_websocket_handshake_and_frame_limit_on_the_real_server(
    out: io.StringIO, tmp_path: Path
) -> None:
    """Spec 004 T021: uvicorn serves the chat WebSocket (wsproto) and caps frames at 64 KiB."""
    from tests.web.ws_raw_client import RawWs, Rejected

    t, stop, result = run_in_thread(FakeProvider(), settings(tmp_path))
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
