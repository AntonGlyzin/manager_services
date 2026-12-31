"""Конфигурация Sentry (читается из окружения процесса)."""

from __future__ import annotations

from dataclasses import dataclass

from settings.env import get_env


@dataclass(frozen=True)
class SentryConfig:
    """Параметры инициализации Sentry SDK."""

    dsn: str = ""
    environment: str = "local"
    release: str = "manager_services@0.4.0"
    traces_sample_rate: float = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.dsn.strip())

    @classmethod
    def from_env(cls) -> "SentryConfig":
        """Собрать конфигурацию из ``SENTRY_*`` переменных окружения."""
        try:
            sample = float(get_env("SENTRY_TRACES_SAMPLE_RATE", "0"))
        except ValueError:
            sample = 0.0
        return cls(
            dsn=get_env("SENTRY_DSN", "").strip(),
            environment=get_env("SENTRY_ENVIRONMENT", "local"),
            release=get_env("SENTRY_RELEASE", "manager_services@0.4.0"),
            traces_sample_rate=sample,
        )
