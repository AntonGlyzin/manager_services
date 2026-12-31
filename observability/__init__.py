"""Наблюдаемость: интеграции Sentry и Prometheus.

- **Sentry** — структурированные ошибки, стек вызовов, привязка к релизу и
  окружению. Включается переменной ``SENTRY_DSN``; без неё — no-op.
- **Prometheus** — сбор числовых метрик с ``/metrics`` (конфиг рядом:
  ``prometheus.yml``, правила алертов — ``alerts.yml``).
"""

from __future__ import annotations

import logging
from typing import Optional

from .config import SentryConfig

DEFAULT_RELEASE = "manager_services@0.4.0"
_initialized = False


def sentry_enabled(config: Optional[SentryConfig] = None) -> bool:
    """Включён ли Sentry (задан ли ``SENTRY_DSN``)."""
    cfg = config if config is not None else SentryConfig.from_env()
    return cfg.enabled


def init_sentry(
    service: str = "web", config: Optional[SentryConfig] = None
) -> bool:
    """Инициализировать Sentry SDK, если задан ``SENTRY_DSN``.

    Минимальная интеграция: DSN, окружение, релиз, тег ``service``.
    Для web подключаются FastAPI/Starlette-интеграции (необработанные исключения
    + контекст запроса). Возвращает True, если Sentry активен.
    """
    global _initialized
    if _initialized:
        return True
    cfg = config if config is not None else SentryConfig.from_env()
    if not cfg.dsn:
        return False
    try:
        import sentry_sdk
        from sentry_sdk.integrations.logging import LoggingIntegration
    except Exception:  # пакет не установлен — Sentry просто выключен
        return False

    integrations = [LoggingIntegration(level=None, event_level=logging.ERROR)]
    if service == "web":
        try:
            from sentry_sdk.integrations.fastapi import FastApiIntegration
            from sentry_sdk.integrations.starlette import StarletteIntegration

            integrations += [StarletteIntegration(), FastApiIntegration()]
        except Exception:  # noqa: BLE001
            pass

    sentry_sdk.init(
        dsn=cfg.dsn,
        environment=cfg.environment,
        release=cfg.release,
        traces_sample_rate=cfg.traces_sample_rate,
        integrations=integrations,
    )
    sentry_sdk.set_tag("service", service)
    _initialized = True
    return True


def capture_exception(exc: BaseException) -> None:
    """Отправить исключение в Sentry (если он активен)."""
    if not _initialized:
        return
    try:
        import sentry_sdk

        sentry_sdk.capture_exception(exc)
    except Exception:  # noqa: BLE001
        pass


def capture_message(message: str, level: str = "info") -> None:
    """Отправить сообщение в Sentry (если он активен)."""
    if not _initialized:
        return
    try:
        import sentry_sdk

        sentry_sdk.capture_message(message, level=level)
    except Exception:  # noqa: BLE001
        pass


__all__ = [
    "DEFAULT_RELEASE",
    "SentryConfig",
    "capture_exception",
    "capture_message",
    "init_sentry",
    "sentry_enabled",
]
