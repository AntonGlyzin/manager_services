"""Наблюдаемость: интеграции Sentry и Prometheus (п.5 решения).

- **Sentry** — структурированные ошибки, стек вызовов, привязка к релизу и
  окружению. Включается переменной ``SENTRY_DSN``; без неё — no-op.
- **Prometheus** — сбор числовых метрик с ``/metrics`` (конфиг рядом:
  ``prometheus.yml``, правила алертов — ``alerts.yml``).
"""

from __future__ import annotations

import logging
import os

DEFAULT_RELEASE = "manager_services@0.4.0"
_initialized = False


def sentry_enabled() -> bool:
    """Включён ли Sentry (задан ли SENTRY_DSN)."""
    return bool(os.environ.get("SENTRY_DSN", "").strip())


def init_sentry(service: str = "web") -> bool:
    """Инициализировать Sentry SDK, если задан ``SENTRY_DSN``.

    Минимальная интеграция: DSN, окружение, релиз, тег ``service``.
    Для web подключаются FastAPI/Starlette-интеграции (необработанные исключения
    + контекст запроса). Возвращает True, если Sentry активен.
    """
    global _initialized
    if _initialized:
        return True
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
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
        dsn=dsn,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "local"),
        release=os.environ.get("SENTRY_RELEASE", DEFAULT_RELEASE),
        traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0")),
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
