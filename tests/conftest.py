"""Shared fixtures. Tests never read a real .env; they only use decoy values."""

import io
from collections.abc import Iterator

import pytest

from entrepataseturnos_agent.log import configure_logging
from tests.contract.mcp_stub import StubMcp, serve

AGENT_ENV_VARS = (
    "LLM_PROVIDER",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "AGENT_VERIFY_CREDENTIALS",
    "LOG_LEVEL",
    "AGENT_HOST",
    "AGENT_PORT",
    "LLM_MODEL",
    "AUTH_JWT_PUBLIC_KEY_FILE",
    "AUTH_JWT_ISSUER",
    "MCP_URL",
    "MCP_TOKEN_FILE",
    "AGENT_MAX_MESSAGE_CHARS",
    "AGENT_MAX_HISTORY_TURNS",
    "AGENT_MAX_TOOL_CALLS",
    "AGENT_TOOL_TIMEOUT_SECONDS",
    "AGENT_TOOL_RESULT_MAX_BYTES",
    "AGENT_MODEL_TIMEOUT_SECONDS",
    "AGENT_REQUEST_DEADLINE_SECONDS",
    "AGENT_MAX_OUTPUT_TOKENS",
    "AGENT_MAX_CONCURRENT_CHATS",
    "AGENT_WS_ALLOWED_ORIGINS",
    "AGENT_WS_AUTH_TIMEOUT_SECONDS",
    "AGENT_WS_IDLE_TIMEOUT_SECONDS",
    "AGENT_WS_PING_INTERVAL_SECONDS",
    "AGENT_WS_MAX_CONNECTIONS",
    "AGENT_WS_MESSAGES_PER_MINUTE",
)


@pytest.fixture
def anyio_backend() -> str:
    """Async tests run on asyncio, the loop uvicorn uses in production."""
    return "asyncio"


@pytest.fixture(autouse=True)
def clean_agent_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Isolate every test from agent settings present in the developer's shell."""
    for name in AGENT_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    yield


@pytest.fixture
def mcp_stub() -> Iterator[StubMcp]:
    """A running MCP stub (see tests/contract/mcp_stub.py); tweak it before the first call."""
    with serve(StubMcp()) as stub:
        yield stub


@pytest.fixture
def logs() -> io.StringIO:
    """Captures the agent's JSON log lines."""
    buf = io.StringIO()
    configure_logging("DEBUG", stream=buf)
    return buf
