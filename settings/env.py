"""Служебные переменные окружения процесса (не редактируются из /settings).

Здесь собраны хелперы для ``DB_PATH``, ``APP_ENV``/``APP_TESTING``,
``SENTRY_*`` и других инфраструктурных env-переменных, которые читаются
при старте/в рантайме и не входят в пользовательскую схему настроек.
"""

from __future__ import annotations

import os


def get_env(name: str, default: str = "") -> str:
    """Значение переменной окружения или ``default``."""
    return os.environ.get(name, default)


def env_truthy(name: str, default: bool = False) -> bool:
    """Истинно ли значение флага окружения (1/true/yes)."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes")


def is_testing_mode() -> bool:
    """Запущены ли тесты (``APP_ENV=test`` или ``APP_TESTING=1/true/yes``)."""
    return (
        os.environ.get("APP_ENV", "").strip().lower() == "test"
        or env_truthy("APP_TESTING", False)
    )
