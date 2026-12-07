"""Anthropic (Claude) adapter. The only module allowed to import the ``anthropic`` SDK."""

from __future__ import annotations

import time
from collections.abc import Callable

import anthropic
import httpx2 as httpx
from pydantic import SecretStr

from entrepataseturnos_agent.llm._retry import Outcome, verify_with_retries


def _classify(exc: Exception) -> Outcome | None:
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return Outcome.AUTH
    if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
        return Outcome.RETRY
    if isinstance(exc, anthropic.APIStatusError):
        return Outcome.RETRY if exc.status_code == 429 or exc.status_code >= 500 else Outcome.FAIL
    if isinstance(exc, anthropic.AnthropicError):
        return Outcome.FAIL
    return None


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        api_key: SecretStr,
        *,
        timeout: float = 10.0,
        max_retries: int = 2,
        backoff_base: float = 0.5,
        http_client: httpx.Client | None = None,
        sleep: Callable[[float], object] = time.sleep,
    ) -> None:
        self.timeout = timeout
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._sleep = sleep
        # SDK retries are disabled: retry policy is explicit and shared across providers.
        self._client = anthropic.Anthropic(
            api_key=api_key.get_secret_value(),
            timeout=timeout,
            max_retries=0,
            http_client=http_client,
        )

    def verify_credentials(self) -> None:
        verify_with_retries(
            self.name,
            self._client.models.list,
            _classify,
            max_retries=self._max_retries,
            backoff_base=self._backoff_base,
            sleep=self._sleep,
        )
