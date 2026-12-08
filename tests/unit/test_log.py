import io
import json
import logging

import pytest

from entrepataseturnos_agent import __version__
from entrepataseturnos_agent.log import configure_logging, get_logger, register_secret


@pytest.fixture
def stream() -> io.StringIO:
    buf = io.StringIO()
    configure_logging("INFO", stream=buf)
    return buf


def lines(buf: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buf.getvalue().splitlines() if line]


def test_emits_json_lines_with_required_fields(stream: io.StringIO) -> None:
    get_logger().info("agent.ready", extra={"provider": "openai"})
    (record,) = lines(stream)
    assert record["event"] == "agent.ready"
    assert record["level"] == "INFO"
    assert record["version"] == __version__
    assert record["provider"] == "openai"
    assert isinstance(record["correlation_id"], str) and record["correlation_id"]
    assert isinstance(record["ts"], str) and str(record["ts"]).endswith("Z")


def test_correlation_id_is_stable_within_process(stream: io.StringIO) -> None:
    log = get_logger()
    log.info("a")
    log.info("b")
    first, second = lines(stream)
    assert first["correlation_id"] == second["correlation_id"]


def test_level_filtering() -> None:
    buf = io.StringIO()
    configure_logging("WARNING", stream=buf)
    get_logger().info("hidden")
    get_logger().warning("shown")
    assert [r["event"] for r in lines(buf)] == ["shown"]


def test_registered_secret_is_masked_everywhere(stream: io.StringIO) -> None:
    secret = "decoy-not-a-pattern-12345"  # noqa: S105 - decoy test value
    register_secret(secret)
    get_logger().error(f"failed with {secret}", extra={"detail": f"x{secret}x"})
    out = stream.getvalue()
    assert secret not in out
    assert "***" in out


@pytest.mark.parametrize(
    "leak",
    [
        "sk-proj-abcdefghijklmnopqrstuvwx",
        "sk-ant-api03-abcdefghijklmnopqrstuvwx",
        "Bearer abcdefghijklmnopqrstuvwx",
    ],
)
def test_secret_patterns_are_masked(stream: io.StringIO, leak: str) -> None:
    get_logger().warning("provider said", extra={"body": f"token={leak} end"})
    assert "abcdefghijklmnopqrstuvwx" not in stream.getvalue()


def test_exceptions_log_type_only_never_traceback(stream: io.StringIO) -> None:
    try:
        raise RuntimeError("boom sk-proj-abcdefghijklmnopqrstuvwx")
    except RuntimeError:
        logging.getLogger("entrepataseturnos_agent").exception("agent.crashed")
    (record,) = lines(stream)
    assert record["error_type"] == "RuntimeError"
    out = stream.getvalue()
    assert "Traceback" not in out
    assert "boom" not in out
    assert "abcdefghijklmnopqrstuvwx" not in out


# --- spec 003: per-request correlation, JWT redaction, pseudonyms ------------------------------


def test_correlation_id_defaults_to_the_process_id(stream: io.StringIO) -> None:
    from entrepataseturnos_agent.log import PROCESS_CORRELATION_ID, current_correlation_id

    assert current_correlation_id() == PROCESS_CORRELATION_ID
    get_logger().info("lifecycle")
    assert lines(stream)[0]["correlation_id"] == PROCESS_CORRELATION_ID


@pytest.mark.anyio
async def test_request_correlation_id_is_scoped_to_its_task(stream: io.StringIO) -> None:
    import anyio

    from entrepataseturnos_agent.log import PROCESS_CORRELATION_ID, new_request_correlation_id

    seen: dict[str, str] = {}

    async def request(name: str) -> None:
        seen[name] = new_request_correlation_id()
        await anyio.sleep(0.01)
        get_logger().info("chat.event", extra={"who": name})

    async with anyio.create_task_group() as tg:
        tg.start_soon(request, "a")
        tg.start_soon(request, "b")
    get_logger().info("after")

    records = lines(stream)
    by_who = {r["who"]: r["correlation_id"] for r in records if "who" in r}
    assert by_who == seen
    assert seen["a"] != seen["b"]
    assert all(len(v) == 32 for v in seen.values())
    assert records[-1]["correlation_id"] == PROCESS_CORRELATION_ID


def test_jwt_shaped_values_are_masked(stream: io.StringIO) -> None:
    from tests.support import sign

    token = sign()
    get_logger().warning("leak", extra={"body": f"x {token} y", "bare": token})
    out = stream.getvalue()
    assert token not in out
    assert token.split(".")[1] not in out


def test_pseudonym_is_short_stable_and_not_a_plain_hash() -> None:
    import hashlib

    from entrepataseturnos_agent.log import pseudonym

    first = pseudonym("42")
    assert first == pseudonym("42")
    assert first != pseudonym("43")
    assert len(first) == 16 and int(first, 16) >= 0
    assert first not in hashlib.sha256(b"42").hexdigest()


def test_pseudonym_key_differs_across_processes() -> None:
    import subprocess
    import sys

    code = "from entrepataseturnos_agent.log import pseudonym; print(pseudonym('42'))"
    runs = {
        subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        ).stdout.strip()
        for _ in range(2)
    }
    assert len(runs) == 2
