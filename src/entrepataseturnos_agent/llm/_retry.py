"""Bounded retry with exponential backoff shared by the adapters (research.md R7)."""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum, auto

from entrepataseturnos_agent.llm.port import ProviderAuthError, ProviderUnavailableError


class Outcome(Enum):
    AUTH = auto()  # credentials rejected: never retried
    RETRY = auto()  # transient: network, timeout, 429, 5xx
    FAIL = auto()  # any other provider error: not retried


def verify_with_retries(
    provider: str,
    call: Callable[[], object],
    classify: Callable[[Exception], Outcome | None],
    *,
    max_retries: int,
    backoff_base: float,
    sleep: Callable[[float], object],
) -> None:
    attempts = 0
    while True:
        attempts += 1
        try:
            call()
            return
        except Exception as exc:
            outcome = classify(exc)
            if outcome is None:
                raise
            # "from None": SDK exceptions may embed request details; never chain them.
            if outcome is Outcome.AUTH:
                raise ProviderAuthError(provider) from None
            if outcome is Outcome.FAIL or attempts > max_retries:
                raise ProviderUnavailableError(provider, attempts) from None
        sleep(backoff_base * 2 ** (attempts - 1))
