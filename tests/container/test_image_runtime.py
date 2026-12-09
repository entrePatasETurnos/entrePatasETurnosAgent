"""Story 1 + 3 at runtime: hardened run, fail fast, graceful stop (FR-007/008/012, SC-005/006).

Since 0.3.0 the image needs the API's public key and an MCP token *file*: they are generated into a
temporary directory and mounted read-only, as the cluster does. The MCP server is unreachable on
purpose: the agent must still become ready (spec 003 FR-019).
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support import public_pem, rsa_key

pytestmark = pytest.mark.container

HARDENED = [
    "--read-only",
    "--tmpfs",
    "/tmp",
    "--cap-drop",
    "ALL",
    "--security-opt",
    "no-new-privileges",
]
DUMMY_KEY = "sk-decoy-runtime-0000000000"  # noqa: S105 - decoy test value


KEY_IN_CONTAINER = "/etc/eptu/auth/jwt-public.pem"
TOKEN_IN_CONTAINER = "/var/run/secrets/mcp/token"


def _events(output: str) -> list[str]:
    return [json.loads(line)["event"] for line in output.splitlines() if line.startswith("{")]


@pytest.fixture
def mounts(tmp_path: Path) -> Iterator[list[str]]:
    """Read-only mounts of a throwaway public key and MCP token, readable by UID 10001."""
    files = tmp_path / "agent-files"
    files.mkdir(mode=0o755)
    (files / "jwt-public.pem").write_bytes(public_pem(rsa_key()))
    (files / "token").write_text("decoy-mcp-token\n")
    for path in files.iterdir():
        path.chmod(0o644)
    yield [
        "-v",
        f"{files / 'jwt-public.pem'}:{KEY_IN_CONTAINER}:ro",
        "-v",
        f"{files / 'token'}:{TOKEN_IN_CONTAINER}:ro",
    ]


def _agent_env(**overrides: str) -> list[str]:
    env = {
        "OPENAI_API_KEY": DUMMY_KEY,
        "AGENT_VERIFY_CREDENTIALS": "false",
        "LLM_MODEL": "placeholder",
        "AUTH_JWT_PUBLIC_KEY_FILE": KEY_IN_CONTAINER,
        "AUTH_JWT_ISSUER": "https://entrepataseturnos.test",
        "MCP_URL": "http://127.0.0.1:9/mcp",  # nothing listens there
        "MCP_TOKEN_FILE": TOKEN_IN_CONTAINER,
        **overrides,
    }
    args: list[str] = []
    for name, value in env.items():
        if value:
            args += ["-e", f"{name}={value}"]
    return args


def _start(image: str, mounts: list[str], *extra: str, **env: str) -> str:
    name = f"agent-test-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            name,
            *HARDENED,
            *mounts,
            *extra,
            *_agent_env(**env),
            image,
        ],
        check=True,
        capture_output=True,
    )
    return name


def _wait_ready(name: str, timeout: float = 15) -> str:
    deadline = time.monotonic() + timeout
    logs = ""
    while time.monotonic() < deadline and "agent.ready" not in logs:
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True).stdout
        time.sleep(0.2)
    return logs


def test_id_is_uid_10001(decoy_image: str) -> None:
    out = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "id", decoy_image],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out.startswith("uid=10001")


def test_missing_key_fails_fast_without_traceback(decoy_image: str) -> None:
    started = time.monotonic()
    proc = subprocess.run(
        ["docker", "run", "--rm", *HARDENED, decoy_image], capture_output=True, text=True
    )
    assert proc.returncode == 2
    assert time.monotonic() - started < 5
    output = proc.stdout + proc.stderr
    assert "Traceback" not in output
    assert "config.invalid" in _events(proc.stdout)
    for name in ("OPENAI_API_KEY", "LLM_MODEL", "AUTH_JWT_PUBLIC_KEY_FILE", "MCP_URL"):
        assert name in proc.stdout


def test_missing_public_key_file_is_exit_2_naming_it(decoy_image: str) -> None:
    proc = subprocess.run(
        ["docker", "run", "--rm", *HARDENED, *_agent_env(), decoy_image],  # no mounts
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    invalid = [e for e in lines if e["event"] == "config.invalid"]
    assert invalid and invalid[0]["invalid"] == ["AUTH_JWT_PUBLIC_KEY_FILE"]
    assert KEY_IN_CONTAINER not in proc.stdout  # names only, never values
    assert "Traceback" not in proc.stdout + proc.stderr


def test_hardened_run_reaches_ready_and_stops_gracefully(
    decoy_image: str, mounts: list[str]
) -> None:
    name = _start(decoy_image, mounts)
    try:
        logs = _wait_ready(name)
        assert "agent.ready" in _events(logs), logs

        started = time.monotonic()
        subprocess.run(["docker", "stop", "-t", "10", name], check=True, capture_output=True)
        assert time.monotonic() - started < 10
        code = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.ExitCode}}", name],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert code == "0"
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True).stdout
        assert _events(logs)[-2:] == ["agent.stopping", "agent.stopped"]
        assert DUMMY_KEY not in logs
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def test_healthz_and_chat_auth_on_port_8000(decoy_image: str, mounts: list[str]) -> None:
    """Probes hit GET :8000/healthz; the release gate POSTs {} to /api/chat without a token."""
    name = _start(decoy_image, mounts, "-p", "127.0.0.1::8000")
    try:
        mapped = subprocess.run(
            ["docker", "port", name, "8000/tcp"], capture_output=True, text=True, check=True
        ).stdout.splitlines()[0]
        deadline = time.monotonic() + 15
        status = 0
        while time.monotonic() < deadline and status != 200:
            try:
                with urllib.request.urlopen(f"http://{mapped}/healthz", timeout=2) as resp:  # noqa: S310
                    status = resp.status
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.2)
        assert status == 200

        request = urllib.request.Request(  # noqa: S310
            f"http://{mapped}/api/chat",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(request, timeout=5)  # noqa: S310
        assert exc.value.code == 401
        assert exc.value.headers["WWW-Authenticate"].startswith("Bearer")
        assert exc.value.headers["Content-Type"].startswith("application/json")
        assert json.loads(exc.value.read())["error"]["code"] == "unauthorized"
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def _mapped_port(name: str) -> tuple[str, int]:
    mapped = subprocess.run(
        ["docker", "port", name, "8000/tcp"], capture_output=True, text=True, check=True
    ).stdout.splitlines()[0]
    host, _, port = mapped.rpartition(":")
    return host, int(port)


def test_chat_websocket_in_the_hardened_image(decoy_image: str, mounts: list[str]) -> None:
    """Spec 004 T042: handshake, origin check, first-frame auth and the drain, through the image."""
    from tests.web.ws_raw_client import RawWs, Rejected

    name = _start(decoy_image, mounts, "-p", "127.0.0.1::8000")
    try:
        assert "agent.ready" in _events(_wait_ready(name))
        _, port = _mapped_port(name)

        with pytest.raises(Rejected) as refused:
            RawWs(port, origin="https://evil.example")
        assert refused.value.status == 403

        bad = RawWs(port)
        bad.send_json({"type": "auth", "token": "invalid"})
        code, seen = bad.expect_close()
        assert code == 4401 and seen[0]["error"]["code"] == "unauthorized"
        bad.sock.close()

        # An open socket (authenticated or not) is told to reconnect on SIGTERM, and the
        # process still exits 0 quickly.
        idle = RawWs(port)
        started = time.monotonic()
        stopper = subprocess.Popen(["docker", "stop", "-t", "10", name])  # noqa: S603
        code, _ = idle.expect_close(timeout=10)
        assert code == 1012
        stopper.wait(15)
        assert time.monotonic() - started < 10
        exit_code = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.ExitCode}}", name],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert exit_code == "0"
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
