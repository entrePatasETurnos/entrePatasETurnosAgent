"""Contract tests run identically against both LLM adapters (constitution Principle V)."""

from __future__ import annotations

from collections.abc import Callable

import httpx2 as httpx
import pytest
from pydantic import SecretStr

from entrepataseturnos_agent.llm.anthropic_adapter import AnthropicProvider
from entrepataseturnos_agent.llm.openai_adapter import OpenAIProvider
from entrepataseturnos_agent.llm.port import (
    LLMProvider,
    ProviderAuthError,
    ProviderModelError,
    ProviderUnavailableError,
)

from .adapter_harness import MODEL, Recorder

DECOY_KEY = "sk-decoy-contract-0000000000"  # noqa: S105 - decoy test value

Factory = Callable[[Recorder, list[float]], LLMProvider]


def make_openai(rec: Recorder, sleeps: list[float]) -> LLMProvider:
    return OpenAIProvider(
        SecretStr(DECOY_KEY), model=MODEL, http_client=rec.client(), sleep=sleeps.append
    )


def make_anthropic(rec: Recorder, sleeps: list[float]) -> LLMProvider:
    return AnthropicProvider(
        SecretStr(DECOY_KEY), model=MODEL, http_client=rec.client(), sleep=sleeps.append
    )


ADAPTERS = [
    pytest.param(make_openai, "openai", id="openai"),
    pytest.param(make_anthropic, "anthropic", id="anthropic"),
]


@pytest.mark.parametrize("factory,name", ADAPTERS)
def test_success(factory: Factory, name: str) -> None:
    rec = Recorder(200)
    provider = factory(rec, [])
    assert isinstance(provider, LLMProvider)
    assert provider.name == name
    provider.verify_credentials()
    assert len(rec.requests) == 1
    assert rec.requests[0].method == "GET"
    assert rec.requests[0].url.path.endswith(f"/models/{MODEL}")
    assert rec.requests[0].url.scheme == "https"


@pytest.mark.parametrize("factory,name", ADAPTERS)
@pytest.mark.parametrize("status", [401, 403])
def test_rejected_key(factory: Factory, name: str, status: int) -> None:
    rec = Recorder(status)
    with pytest.raises(ProviderAuthError) as exc:
        factory(rec, []).verify_credentials()
    assert exc.value.provider == name
    assert DECOY_KEY not in str(exc.value)
    assert len(rec.requests) == 1, "auth failures are never retried"


@pytest.mark.parametrize("factory,name", ADAPTERS)
@pytest.mark.parametrize(
    "failure",
    [500, 503, 429, httpx.ConnectError("down"), httpx.ReadTimeout("slow")],
    ids=["500", "503", "429", "connect", "timeout"],
)
def test_unavailable_after_two_retries(
    factory: Factory, name: str, failure: int | Exception
) -> None:
    rec = Recorder(failure)
    sleeps: list[float] = []
    with pytest.raises(ProviderUnavailableError) as exc:
        factory(rec, sleeps).verify_credentials()
    assert exc.value.attempts == 3
    assert len(rec.requests) == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0], "exponential backoff"
    assert DECOY_KEY not in str(exc.value)
    assert exc.value.__cause__ is None and exc.value.__suppress_context__


@pytest.mark.parametrize("factory,name", ADAPTERS)
def test_recovers_after_transient_failure(factory: Factory, name: str) -> None:
    rec = Recorder(503, 200)
    factory(rec, []).verify_credentials()
    assert len(rec.requests) == 2


@pytest.mark.parametrize("factory,name", ADAPTERS)
def test_other_client_error_is_unavailable_without_retry(factory: Factory, name: str) -> None:
    rec = Recorder(400)
    with pytest.raises(ProviderUnavailableError) as exc:
        factory(rec, []).verify_credentials()
    assert exc.value.attempts == 1


@pytest.mark.parametrize("factory,name", ADAPTERS)
def test_unknown_model_is_a_model_error(factory: Factory, name: str) -> None:
    rec = Recorder(404)
    with pytest.raises(ProviderModelError) as exc:
        factory(rec, []).verify_credentials()
    assert exc.value.provider == name
    assert len(rec.requests) == 1


def test_default_timeout_is_ten_seconds() -> None:
    assert OpenAIProvider(SecretStr(DECOY_KEY), model=MODEL).timeout == 10.0
    assert AnthropicProvider(SecretStr(DECOY_KEY), model=MODEL).timeout == 10.0
