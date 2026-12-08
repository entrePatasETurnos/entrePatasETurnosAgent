"""Bounded retry with exponential backoff shared by the adapters (research.md R7)."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from enum import Enum, auto

import anyio

from entrepataseturnos_agent.llm.port import (
    ProviderAuthError,
    ProviderRequestError,
    ProviderUnavailableError,
)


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


async def call_with_retries[T](
    provider: str,
    call: Callable[[], Awaitable[T]],
    classify: Callable[[Exception], Outcome | None],
    *,
    max_retries: int,
    backoff_base: float,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[object]] = anyio.sleep,
) -> T:
    """Async variant for model calls: never sleeps past ``deadline`` (a ``clock()`` value)."""
    attempts = 0
    while True:
        attempts += 1
        try:
            return await call()
        except Exception as exc:
            outcome = classify(exc)
            if outcome is None:
                raise
            if outcome is Outcome.AUTH:
                raise ProviderAuthError(provider) from None
            if outcome is Outcome.FAIL:
                raise ProviderRequestError(provider) from None
            delay = backoff_base * 2 ** (attempts - 1)
            out_of_time = deadline is not None and clock() + delay >= deadline
            if attempts > max_retries or out_of_time:
                raise ProviderUnavailableError(provider, attempts) from None
        await sleep(delay)
