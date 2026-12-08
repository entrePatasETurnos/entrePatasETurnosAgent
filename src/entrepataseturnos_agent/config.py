"""Runtime settings, read from the process environment only (research.md R6).

The container never reads a ``.env`` file itself: ``docker run --env-file .env`` turns it into
environment variables. Errors carry environment-variable *names* only, never values.
"""

from __future__ import annotations

from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Provider = Literal["openai", "anthropic"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

ENV_NAMES: dict[str, str] = {
    "llm_provider": "LLM_PROVIDER",
    "openai_api_key": "OPENAI_API_KEY",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "verify_credentials": "AGENT_VERIFY_CREDENTIALS",
    "log_level": "LOG_LEVEL",
    "http_host": "AGENT_HOST",
    "http_port": "AGENT_PORT",
}
PROVIDER_KEY_FIELD: dict[str, str] = {
    "openai": "openai_api_key",
    "anthropic": "anthropic_api_key",
}


class ConfigError(Exception):
    def __init__(self, missing: list[str], invalid: list[str]) -> None:
        self.missing = sorted(missing)
        self.invalid = sorted(invalid)
        super().__init__(f"missing={self.missing} invalid={self.invalid}")


def _env(field: str) -> AliasChoices:
    return AliasChoices(ENV_NAMES[field], field)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None,
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
        hide_input_in_errors=True,
    )

    llm_provider: Provider = Field(default="openai", validation_alias=_env("llm_provider"))
    openai_api_key: SecretStr | None = Field(default=None, validation_alias=_env("openai_api_key"))
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=_env("anthropic_api_key")
    )
    verify_credentials: bool = Field(default=True, validation_alias=_env("verify_credentials"))
    log_level: LogLevel = Field(default="INFO", validation_alias=_env("log_level"))
    # All interfaces by default: the kubelet probes the pod IP, not loopback.
    http_host: str = Field(
        default="0.0.0.0",  # noqa: S104  # nosec B104
        validation_alias=_env("http_host"),
    )
    http_port: int = Field(default=8000, ge=0, le=65535, validation_alias=_env("http_port"))

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _lower(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("openai_api_key", "anthropic_api_key", mode="before")
    @classmethod
    def _key(cls, value: object) -> object:
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str):
            if value == "":
                return None  # unset placeholder, e.g. "ANTHROPIC_API_KEY=" in .env.example
            if value != value.strip():
                raise ValueError("must not have surrounding whitespace")
        return value

    def api_key_for(self, provider: str) -> SecretStr | None:
        key: SecretStr | None = getattr(self, PROVIDER_KEY_FIELD[provider])
        return key


def _env_name(loc: tuple[int | str, ...]) -> str:
    head = str(loc[0]) if loc else "?"
    return ENV_NAMES.get(head, head.upper())


def load_settings() -> Settings:
    try:
        settings = Settings()
    except ValidationError as exc:
        invalid = sorted({_env_name(err["loc"]) for err in exc.errors()})
        raise ConfigError(missing=[], invalid=invalid) from None
    if settings.api_key_for(settings.llm_provider) is None:
        field = PROVIDER_KEY_FIELD[settings.llm_provider]
        raise ConfigError(missing=[ENV_NAMES[field]], invalid=[])
    return settings
