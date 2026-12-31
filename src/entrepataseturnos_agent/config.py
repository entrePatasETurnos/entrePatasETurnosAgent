"""Runtime settings, read from the process environment only (research.md R6).

The container never reads a ``.env`` file itself: ``docker run --env-file .env`` turns it into
environment variables. Errors carry environment-variable *names* only, never values.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import (
    AliasChoices,
    Field,
    PrivateAttr,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

ENV_NAMES: dict[str, str] = {
    "openai_api_key": "OPENAI_API_KEY",
    "llm_model": "LLM_MODEL",
    "log_level": "LOG_LEVEL",
    "http_host": "AGENT_HOST",
    "http_port": "AGENT_PORT",
    # spec 003
    "auth_jwt_public_key_file": "AUTH_JWT_PUBLIC_KEY_FILE",
    "auth_jwt_issuer": "AUTH_JWT_ISSUER",
    "mcp_url": "MCP_URL",
    "mcp_token_file": "MCP_TOKEN_FILE",  # noqa: S105  # nosec B105 - a variable name
    "max_message_chars": "AGENT_MAX_MESSAGE_CHARS",
    "max_history_turns": "AGENT_MAX_HISTORY_TURNS",
    "tool_timeout_seconds": "AGENT_TOOL_TIMEOUT_SECONDS",
    "tool_result_max_bytes": "AGENT_TOOL_RESULT_MAX_BYTES",
    "request_deadline_seconds": "AGENT_REQUEST_DEADLINE_SECONDS",
    "max_concurrent_chats": "AGENT_MAX_CONCURRENT_CHATS",
    # spec 004
    "ws_allowed_origins": "AGENT_WS_ALLOWED_ORIGINS",
    "ws_auth_timeout_seconds": "AGENT_WS_AUTH_TIMEOUT_SECONDS",
    "ws_idle_timeout_seconds": "AGENT_WS_IDLE_TIMEOUT_SECONDS",
    "ws_ping_interval_seconds": "AGENT_WS_PING_INTERVAL_SECONDS",
    "ws_max_connections": "AGENT_WS_MAX_CONNECTIONS",
    "ws_messages_per_minute": "AGENT_WS_MESSAGES_PER_MINUTE",
}
DEFAULT_WS_ORIGIN = "https://www.entrepataseturnos.com"
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})
MIN_RSA_BITS = 2048


class ConfigError(Exception):
    def __init__(self, missing: list[str], invalid: list[str]) -> None:
        self.missing = sorted(missing)
        self.invalid = sorted(invalid)
        super().__init__(f"missing={self.missing} invalid={self.invalid}")


def _env(field: str) -> AliasChoices:
    return AliasChoices(ENV_NAMES[field], field)


def parse_origins(value: str) -> frozenset[str]:
    """Comma-separated web origins: ``https://host[:port]``, or ``http://`` for local hosts only.

    Returned normalized (lower-case scheme and host) so they compare equal to a browser's
    ``Origin`` header. Errors never echo the value.
    """
    origins: set[str] = set()
    for raw in value.split(","):
        item = raw.strip()
        if not item:
            continue
        parts = urlsplit(item)
        try:
            port = parts.port
        except ValueError:
            raise ValueError("must be a list of web origins") from None
        host = parts.hostname
        ok = (
            host is not None
            and parts.scheme.lower() in ("http", "https")
            and (parts.scheme.lower() == "https" or host in _LOCAL_HOSTS)
            and parts.username is None
            and parts.path == ""
            and not parts.query
            and not parts.fragment
            and not item.endswith(("?", "#"))
        )
        if not ok:
            raise ValueError("must be a list of web origins")
        origins.add(f"{parts.scheme.lower()}://{host}" + (f":{port}" if port else ""))
    return frozenset(origins)


def read_rsa_public_key(path: Path) -> RSAPublicKey:
    """Load a PEM RSA public key of at least MIN_RSA_BITS.

    Errors never include the path or the file content.
    """
    try:
        key = load_pem_public_key(path.read_bytes())
    except (OSError, ValueError, TypeError):
        raise ValueError("must be a readable PEM public key") from None
    if not isinstance(key, RSAPublicKey) or key.key_size < MIN_RSA_BITS:
        raise ValueError(f"must be an RSA public key of at least {MIN_RSA_BITS} bits")
    return key


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None,
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
        hide_input_in_errors=True,
    )

    openai_api_key: SecretStr = Field(validation_alias=_env("openai_api_key"))
    llm_model: str = Field(
        min_length=1, max_length=200, pattern=r"^\S+$", validation_alias=_env("llm_model")
    )
    log_level: LogLevel = Field(default="INFO", validation_alias=_env("log_level"))
    # All interfaces by default: the kubelet probes the pod IP, not loopback.
    http_host: str = Field(
        default="0.0.0.0",  # noqa: S104  # nosec B104
        validation_alias=_env("http_host"),
    )
    http_port: int = Field(default=8000, ge=0, le=65535, validation_alias=_env("http_port"))

    # --- spec 003 (data-model.md §1) ---
    auth_jwt_public_key_file: Path = Field(validation_alias=_env("auth_jwt_public_key_file"))
    auth_jwt_issuer: str = Field(min_length=1, validation_alias=_env("auth_jwt_issuer"))
    mcp_url: str = Field(validation_alias=_env("mcp_url"))
    mcp_token_file: Path = Field(validation_alias=_env("mcp_token_file"))
    max_message_chars: int = Field(4000, ge=1, le=16000, validation_alias=_env("max_message_chars"))
    max_history_turns: int = Field(50, ge=0, le=200, validation_alias=_env("max_history_turns"))
    tool_timeout_seconds: float = Field(
        20, ge=1, le=60, validation_alias=_env("tool_timeout_seconds")
    )
    tool_result_max_bytes: int = Field(
        32768, ge=1024, le=262144, validation_alias=_env("tool_result_max_bytes")
    )
    request_deadline_seconds: float = Field(
        110, ge=10, le=115, validation_alias=_env("request_deadline_seconds")
    )
    max_concurrent_chats: int = Field(
        16, ge=1, le=256, validation_alias=_env("max_concurrent_chats")
    )

    # spec 004: the WebSocket on /api/chat (data-model.md §6)
    ws_allowed_origins: str = Field(DEFAULT_WS_ORIGIN, validation_alias=_env("ws_allowed_origins"))
    ws_auth_timeout_seconds: float = Field(
        10, ge=1, le=60, validation_alias=_env("ws_auth_timeout_seconds")
    )
    ws_idle_timeout_seconds: float = Field(
        900, ge=60, le=3600, validation_alias=_env("ws_idle_timeout_seconds")
    )
    ws_ping_interval_seconds: float = Field(
        30, ge=5, le=60, validation_alias=_env("ws_ping_interval_seconds")
    )
    ws_max_connections: int = Field(64, ge=1, le=1024, validation_alias=_env("ws_max_connections"))
    ws_messages_per_minute: int = Field(
        30, ge=1, le=120, validation_alias=_env("ws_messages_per_minute")
    )

    _jwt_public_key: RSAPublicKey | None = PrivateAttr(default=None)

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("mcp_url")
    @classmethod
    def _mcp_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be an http(s) URL with a host")
        return value

    @field_validator("ws_allowed_origins")
    @classmethod
    def _ws_allowed_origins(cls, value: str) -> str:
        return ",".join(sorted(parse_origins(value)))

    @property
    def ws_origins(self) -> frozenset[str]:
        """Browser origins allowed to open the chat WebSocket (empty: none)."""
        return frozenset(o for o in self.ws_allowed_origins.split(",") if o)

    @field_validator("openai_api_key")
    @classmethod
    def _openai_api_key(cls, value: SecretStr) -> SecretStr:
        key = value.get_secret_value().strip()
        if not key or key == "replace-me":  # the placeholder of .env.example
            raise ValueError("must be a real key")
        return SecretStr(key)

    @field_validator("auth_jwt_public_key_file")
    @classmethod
    def _public_key_file(cls, value: Path) -> Path:
        read_rsa_public_key(value)  # fail at startup, never at the first request
        return value

    @model_validator(mode="after")
    def _load_public_key(self) -> Settings:
        self._jwt_public_key = read_rsa_public_key(self.auth_jwt_public_key_file)
        return self

    @property
    def jwt_public_key(self) -> RSAPublicKey:
        """The API's token-signing public key, loaded once when the settings were validated."""
        if self._jwt_public_key is None:  # pragma: no cover - set by the validator
            self._jwt_public_key = read_rsa_public_key(self.auth_jwt_public_key_file)
        return self._jwt_public_key


def _env_name(loc: tuple[int | str, ...]) -> str:
    head = str(loc[0]) if loc else "?"
    return ENV_NAMES.get(head, head.upper())


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        errors = exc.errors()
        missing = {_env_name(e["loc"]) for e in errors if e["type"] == "missing"}
        invalid = {_env_name(e["loc"]) for e in errors if e["type"] != "missing"}
        raise ConfigError(missing=sorted(missing), invalid=sorted(invalid)) from None
