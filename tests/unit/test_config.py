from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from entrepataseturnos_agent.config import ConfigError, load_settings
from tests.support import ISSUER, MODEL, agent_env, public_pem, rsa_key

DECOY_OPENAI = "sk-decoy-openai-000000000000"  # noqa: S105 - decoy test value
DECOY_ANTHROPIC = "sk-ant-decoy-000000000000"  # noqa: S105 - decoy test value


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    """A complete, valid environment; each test removes or changes what it checks."""
    values = agent_env(tmp_path)
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return values


def test_defaults_with_openai_key(env: dict[str, str]) -> None:
    s = load_settings()
    assert s.llm_provider == "openai"
    assert s.verify_credentials is True
    assert s.log_level == "INFO"
    assert s.openai_api_key is not None
    assert s.openai_api_key.get_secret_value() == env["OPENAI_API_KEY"]
    assert s.anthropic_api_key is None


def test_missing_openai_key_reports_name_only(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.missing == ["OPENAI_API_KEY"]
    assert exc.value.invalid == []


def test_anthropic_provider_requires_only_anthropic_key(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.missing == ["ANTHROPIC_API_KEY"]

    monkeypatch.setenv("ANTHROPIC_API_KEY", DECOY_ANTHROPIC)
    s = load_settings()
    assert s.llm_provider == "anthropic"
    assert s.openai_api_key is None


def test_provider_is_case_insensitive(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "Anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", DECOY_ANTHROPIC)
    assert load_settings().llm_provider == "anthropic"


def test_unknown_provider_is_invalid(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert "LLM_PROVIDER" in exc.value.invalid


def test_empty_key_counts_as_missing(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.missing == ["OPENAI_API_KEY"]


def test_key_with_surrounding_whitespace_is_invalid(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", f" {DECOY_OPENAI} ")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.invalid == ["OPENAI_API_KEY"]
    assert DECOY_OPENAI not in str(exc.value)


@pytest.mark.parametrize("value,expected", [("false", False), ("0", False), ("true", True)])
def test_verify_credentials_flag(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, value: str, expected: bool
) -> None:
    monkeypatch.setenv("AGENT_VERIFY_CREDENTIALS", value)
    assert load_settings().verify_credentials is expected


def test_invalid_verify_flag(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_VERIFY_CREDENTIALS", "maybe")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.invalid == ["AGENT_VERIFY_CREDENTIALS"]


def test_log_level(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "debug")
    assert load_settings().log_level == "DEBUG"
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.invalid == ["LOG_LEVEL"]


def test_repr_and_str_never_expose_keys(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", DECOY_ANTHROPIC)
    s = load_settings()
    for rendered in (repr(s), str(s), s.model_dump_json()):
        assert DECOY_OPENAI not in rendered
        assert DECOY_ANTHROPIC not in rendered
        assert "BEGIN PUBLIC KEY" not in rendered


def test_does_not_read_dotenv_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text(f"OPENAI_API_KEY={DECOY_OPENAI}\n")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError):
        load_settings()


# --- spec 003: required settings ---------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["LLM_MODEL", "AUTH_JWT_PUBLIC_KEY_FILE", "AUTH_JWT_ISSUER", "MCP_URL", "MCP_TOKEN_FILE"],
)
def test_new_required_settings(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.delenv(name)
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert name in exc.value.invalid + exc.value.missing


def test_required_settings_loaded(env: dict[str, str]) -> None:
    s = load_settings()
    assert s.llm_model == MODEL
    assert s.auth_jwt_issuer == ISSUER
    assert s.mcp_url == "http://127.0.0.1:9/mcp"
    assert s.mcp_token_file == Path(env["MCP_TOKEN_FILE"])
    assert s.jwt_public_key.key_size == 2048


@pytest.mark.parametrize("value", ["has space", "x" * 201, " "])
def test_llm_model_rules(env: dict[str, str], monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    # "non-empty string ≤ 200, no whitespace"
    monkeypatch.setenv("LLM_MODEL", value)
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.invalid == ["LLM_MODEL"]


def _ec_pem() -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


@pytest.mark.parametrize(
    "content",
    [None, b"not a pem", _ec_pem(), public_pem(rsa_key(bits=1024))],
    ids=["missing-file", "not-pem", "ec-key", "rsa-1024"],
)
def test_public_key_must_be_rsa_2048(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: bytes | None
) -> None:
    # "readable PEM RSA public key ≥ 2048 bits"
    path = tmp_path / "bad.pem"
    if content is not None:
        path.write_bytes(content)
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY_FILE", str(path))
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.invalid == ["AUTH_JWT_PUBLIC_KEY_FILE"]
    assert str(path) not in str(exc.value)


def test_issuer_must_be_non_empty(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTH_JWT_ISSUER", "")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert "AUTH_JWT_ISSUER" in exc.value.invalid + exc.value.missing


@pytest.mark.parametrize("value", ["ftp://x/mcp", "http:///mcp", "eptu-mcp/mcp", ""])
def test_mcp_url_rules(env: dict[str, str], monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    # "scheme http/https, host present"
    monkeypatch.setenv("MCP_URL", value)
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert "MCP_URL" in exc.value.invalid + exc.value.missing


def test_mcp_token_file_is_not_read_at_load(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MCP_TOKEN_FILE", str(tmp_path / "does-not-exist-yet"))
    assert load_settings().mcp_token_file.name == "does-not-exist-yet"


LIMITS = {
    # env var: (field, default, lowest valid, highest valid, below, above)
    "AGENT_MAX_MESSAGE_CHARS": ("max_message_chars", 4000, "1", "16000", "0", "16001"),
    "AGENT_MAX_HISTORY_TURNS": ("max_history_turns", 50, "0", "200", "-1", "201"),
    "AGENT_MAX_TOOL_CALLS": ("max_tool_calls", 8, "0", "20", "-1", "21"),
    "AGENT_TOOL_TIMEOUT_SECONDS": ("tool_timeout_seconds", 20, "1", "60", "0.5", "61"),
    "AGENT_TOOL_RESULT_MAX_BYTES": (
        "tool_result_max_bytes",
        32768,
        "1024",
        "262144",
        "1023",
        "262145",
    ),
    "AGENT_MODEL_TIMEOUT_SECONDS": ("model_timeout_seconds", 60, "5", "110", "4", "111"),
    "AGENT_REQUEST_DEADLINE_SECONDS": ("request_deadline_seconds", 110, "10", "115", "9", "116"),
    "AGENT_MAX_OUTPUT_TOKENS": ("max_output_tokens", 1024, "64", "8192", "63", "8193"),
    "AGENT_MAX_CONCURRENT_CHATS": ("max_concurrent_chats", 16, "1", "256", "0", "257"),
    # spec 004 (data-model.md §6)
    "AGENT_WS_AUTH_TIMEOUT_SECONDS": ("ws_auth_timeout_seconds", 10, "1", "60", "0", "61"),
    "AGENT_WS_IDLE_TIMEOUT_SECONDS": ("ws_idle_timeout_seconds", 900, "60", "3600", "59", "3601"),
    "AGENT_WS_PING_INTERVAL_SECONDS": ("ws_ping_interval_seconds", 30, "5", "60", "4", "61"),
    "AGENT_WS_MAX_CONNECTIONS": ("ws_max_connections", 64, "1", "1024", "0", "1025"),
    "AGENT_WS_MESSAGES_PER_MINUTE": ("ws_messages_per_minute", 30, "1", "120", "0", "121"),
}


@pytest.mark.parametrize("name", sorted(LIMITS))
def test_limit_defaults_and_ranges(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    field, default, low, high, below, above = LIMITS[name]
    assert getattr(load_settings(), field) == default
    for ok in (low, high):
        monkeypatch.setenv(name, ok)
        assert getattr(load_settings(), field) == type(default)(float(ok))
    for bad in (below, above, "lots"):
        monkeypatch.setenv(name, bad)
        with pytest.raises(ConfigError) as exc:
            load_settings()
        assert exc.value.invalid == [name]
        assert bad not in str(exc.value) or bad in name


def test_all_missing_variables_are_reported_together(monkeypatch: pytest.MonkeyPatch) -> None:
    # Nothing configured at all: one log line must name every variable to set.
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.missing == sorted(
        [
            "AUTH_JWT_ISSUER",
            "AUTH_JWT_PUBLIC_KEY_FILE",
            "LLM_MODEL",
            "MCP_TOKEN_FILE",
            "MCP_URL",
            "OPENAI_API_KEY",
        ]
    )
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert "ANTHROPIC_API_KEY" in exc.value.missing and "OPENAI_API_KEY" not in exc.value.missing


def test_ws_allowed_origins_default(env: dict[str, str]) -> None:
    assert load_settings().ws_origins == frozenset({"https://www.entrepataseturnos.com"})


@pytest.mark.parametrize(
    "value,expected",
    [
        (
            "https://a.example, https://b.example:8443",
            {"https://a.example", "https://b.example:8443"},
        ),
        ("HTTPS://WWW.Example.COM", {"https://www.example.com"}),
        ("http://localhost:3000", {"http://localhost:3000"}),
        ("http://127.0.0.1:5173", {"http://127.0.0.1:5173"}),
        ("", set()),
    ],
)
def test_ws_allowed_origins_valid(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, value: str, expected: set[str]
) -> None:
    monkeypatch.setenv("AGENT_WS_ALLOWED_ORIGINS", value)
    assert load_settings().ws_origins == frozenset(expected)


@pytest.mark.parametrize(
    "value",
    [
        "http://evil.example",
        "https://a.example/path",
        "https://a.example/",
        "https://a.example?x=1",
        "https://user@a.example",
        "a.example",
        "wss://a.example",
        "https://",
        "https://a.example:notaport",
    ],
)
def test_ws_allowed_origins_invalid(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("AGENT_WS_ALLOWED_ORIGINS", value)
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.invalid == ["AGENT_WS_ALLOWED_ORIGINS"]
    assert value not in str(exc.value)
