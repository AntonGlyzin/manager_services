"""Единая схема и хранилище настроек приложения.

Пакет содержит единственный источник истины о параметрах (``settings.schema``)
и низкоуровневую работу с ``.env``/окружением (``settings.store``).
"""

from .schema import (
    DEFAULT_EXTERNAL_MODEL,
    DEFAULTS,
    GROUPS,
    HIDDEN_FROM_PAYLOAD_KEYS,
    INDEX_AFFECTING_KEYS,
    SETTINGS,
    SettingSpec,
    SettingsGroup,
    SettingsValidationError,
    build_settings_groups,
    coerce_setting_value,
    is_truthy,
    validate_context_budget,
)
from .store import SettingsStore, read_env_file

__all__ = [
    "DEFAULT_EXTERNAL_MODEL",
    "DEFAULTS",
    "GROUPS",
    "HIDDEN_FROM_PAYLOAD_KEYS",
    "INDEX_AFFECTING_KEYS",
    "SETTINGS",
    "SettingSpec",
    "SettingsGroup",
    "SettingsStore",
    "SettingsValidationError",
    "build_settings_groups",
    "coerce_setting_value",
    "is_truthy",
    "read_env_file",
    "validate_context_budget",
]
