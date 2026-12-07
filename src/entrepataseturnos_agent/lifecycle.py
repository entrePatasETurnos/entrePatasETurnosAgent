"""Agent lifecycle: STARTING → VERIFYING → READY → STOPPING → STOPPED (data-model.md).

Exit codes and log events are a public contract (contracts/container-interface.md).
"""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable
from types import FrameType
from typing import Any

from entrepataseturnos_agent.config import ConfigError, Settings, load_settings
from entrepataseturnos_agent.llm import create_provider
from entrepataseturnos_agent.llm.port import (
    LLMProvider,
    ProviderAuthError,
    ProviderUnavailableError,
)
from entrepataseturnos_agent.log import get_logger, register_secret

EXIT_OK = 0
EXIT_CRASH = 1
EXIT_CONFIG = 2
EXIT_AUTH = 3
EXIT_UNAVAILABLE = 4

_STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)


def run(
    *,
    load: Callable[[], Settings] = load_settings,
    provider_factory: Callable[[Settings], LLMProvider] = create_provider,
    stop_event: threading.Event | None = None,
    install_signals: bool = True,
) -> int:
    log = get_logger()
    stop = stop_event or threading.Event()
    received: list[str] = []
    previous: dict[signal.Signals, Any] = {}

    def on_signal(signum: int, _frame: FrameType | None) -> None:
        received.append(signal.Signals(signum).name)
        stop.set()

    if install_signals:
        for sig in _STOP_SIGNALS:
            previous[sig] = signal.signal(sig, on_signal)
    try:
        log.info("agent.starting")
        try:
            settings = load()
        except ConfigError as exc:
            log.error("config.invalid", extra={"missing": exc.missing, "invalid": exc.invalid})
            return EXIT_CONFIG

        for key in (settings.openai_api_key, settings.anthropic_api_key):
            register_secret(key.get_secret_value() if key else None)
        log.setLevel(settings.log_level)

        provider = provider_factory(settings)
        fields = {"provider": provider.name}
        if settings.verify_credentials:
            log.info("provider.verifying", extra=fields)
            try:
                provider.verify_credentials()
            except ProviderAuthError:
                log.error("provider.auth_failed", extra=fields)
                return EXIT_AUTH
            except ProviderUnavailableError as exc:
                log.error("provider.unavailable", extra={**fields, "attempts": exc.attempts})
                return EXIT_UNAVAILABLE
        else:
            log.warning("provider.verify_skipped", extra=fields)

        log.info("agent.ready", extra=fields)
        # Short waits keep the main thread responsive to signal handlers.
        while not stop.wait(timeout=0.5):
            pass
        log.info("agent.stopping", extra={"signal": received[0] if received else None})
        log.info("agent.stopped")
        return EXIT_OK
    except Exception:
        # Logged as event + error_type only: no traceback, no exception message.
        log.exception("agent.crashed")
        return EXIT_CRASH
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
