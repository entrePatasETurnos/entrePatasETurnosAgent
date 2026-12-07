import pytest

from entrepataseturnos_agent.config import ConfigError, load_settings

DECOY_OPENAI = "sk-decoy-openai-000000000000"  # noqa: S105 - decoy test value
DECOY_ANTHROPIC = "sk-ant-decoy-000000000000"  # noqa: S105 - decoy test value


def test_defaults_with_openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", DECOY_OPENAI)
    s = load_settings()
    assert s.llm_provider == "openai"
    assert s.verify_credentials is True
    assert s.log_level == "INFO"
    assert s.openai_api_key is not None
    assert s.openai_api_key.get_secret_value() == DECOY_OPENAI
    assert s.anthropic_api_key is None


def test_missing_openai_key_reports_name_only() -> None:
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.missing == ["OPENAI_API_KEY"]
    assert exc.value.invalid == []


def test_anthropic_provider_requires_only_anthropic_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.missing == ["ANTHROPIC_API_KEY"]

    monkeypatch.setenv("ANTHROPIC_API_KEY", DECOY_ANTHROPIC)
    s = load_settings()
    assert s.llm_provider == "anthropic"
    assert s.openai_api_key is None


def test_provider_is_case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "Anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", DECOY_ANTHROPIC)
    assert load_settings().llm_provider == "anthropic"


def test_unknown_provider_is_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert "LLM_PROVIDER" in exc.value.invalid


def test_empty_key_counts_as_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.missing == ["OPENAI_API_KEY"]


def test_key_with_surrounding_whitespace_is_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", f" {DECOY_OPENAI} ")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.invalid == ["OPENAI_API_KEY"]
    assert DECOY_OPENAI not in str(exc.value)


@pytest.mark.parametrize("value,expected", [("false", False), ("0", False), ("true", True)])
def test_verify_credentials_flag(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: bool
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", DECOY_OPENAI)
    monkeypatch.setenv("AGENT_VERIFY_CREDENTIALS", value)
    assert load_settings().verify_credentials is expected


def test_invalid_verify_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", DECOY_OPENAI)
    monkeypatch.setenv("AGENT_VERIFY_CREDENTIALS", "maybe")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.invalid == ["AGENT_VERIFY_CREDENTIALS"]


def test_log_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", DECOY_OPENAI)
    monkeypatch.setenv("LOG_LEVEL", "debug")
    assert load_settings().log_level == "DEBUG"
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert exc.value.invalid == ["LOG_LEVEL"]


def test_repr_and_str_never_expose_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", DECOY_OPENAI)
    monkeypatch.setenv("ANTHROPIC_API_KEY", DECOY_ANTHROPIC)
    s = load_settings()
    for rendered in (repr(s), str(s), s.model_dump_json()):
        assert DECOY_OPENAI not in rendered
        assert DECOY_ANTHROPIC not in rendered


def test_does_not_read_dotenv_file(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> None:
    import pathlib

    assert isinstance(tmp_path, pathlib.Path)
    (tmp_path / ".env").write_text(f"OPENAI_API_KEY={DECOY_OPENAI}\n")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError):
        load_settings()
