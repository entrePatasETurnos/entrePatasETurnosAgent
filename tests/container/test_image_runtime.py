"""Story 1 + 3 at runtime: hardened run, fail fast, graceful stop (FR-007/008/012, SC-005/006)."""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
import uuid

import pytest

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


def _events(output: str) -> list[str]:
    return [json.loads(line)["event"] for line in output.splitlines() if line.startswith("{")]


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
    assert "OPENAI_API_KEY" in proc.stdout


def test_hardened_run_reaches_ready_and_stops_gracefully(decoy_image: str) -> None:
    name = f"agent-test-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            name,
            *HARDENED,
            "-e",
            f"OPENAI_API_KEY={DUMMY_KEY}",
            "-e",
            "AGENT_VERIFY_CREDENTIALS=false",
            decoy_image,
        ],
        check=True,
        capture_output=True,
    )
    try:
        deadline = time.monotonic() + 10
        logs = ""
        while time.monotonic() < deadline and "agent.ready" not in logs:
            logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True).stdout
            time.sleep(0.2)
        assert "agent.ready" in _events(logs)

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


def test_healthz_served_on_port_8000(decoy_image: str) -> None:
    """The Kubernetes probes hit GET :8000/healthz; it must answer 200 once READY."""
    name = f"agent-test-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            name,
            *HARDENED,
            "-p",
            "127.0.0.1::8000",
            "-e",
            f"OPENAI_API_KEY={DUMMY_KEY}",
            "-e",
            "AGENT_VERIFY_CREDENTIALS=false",
            decoy_image,
        ],
        check=True,
        capture_output=True,
    )
    try:
        mapped = subprocess.run(
            ["docker", "port", name, "8000/tcp"], capture_output=True, text=True, check=True
        ).stdout.splitlines()[0]
        url = f"http://{mapped}/healthz"
        deadline = time.monotonic() + 10
        status = 0
        while time.monotonic() < deadline and status != 200:
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:  # noqa: S310
                    status = resp.status
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.2)
        assert status == 200
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
