"""Настройки приложения: совместимый фасад над ``settings/``.

Единый источник истины о параметрах — ``settings.schema``; низкоуровневая
работа с ``.env``/окружением — ``settings.store``. Этот модуль сохраняет
прежний публичный API (``get_setting``, ``env_flag``, ``save_settings`` и т.д.),
чтобы существующие слои (``ai/``, ``rag/``, ``runtime/``) продолжали работать
без изменений.

Секретный ключ внешней LLM можно хранить в файле ``~/.opencode-token``
(используется как fallback).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

from settings.schema import (
    DEFAULT_EXTERNAL_MODEL,
    DEFAULTS,
    INDEX_AFFECTING_KEYS,
    SETTINGS,
)
from app_paths import APP_DIR, ensure_runtime_dirs
from settings.store import SettingsStore

ROOT = APP_DIR
ENV_PATH = ROOT / ".env"
TOKEN_PATH = Path(os.path.expanduser("~/.opencode-token"))
DEEPSEEK_TOKEN_PATH = Path(os.path.expanduser("~/.deepseek-token"))

_store = SettingsStore(lambda: ENV_PATH, defaults=DEFAULTS)


def get_settings_store() -> SettingsStore:
    """Хранилище настроек (для DI и новых прикладных сервисов)."""
    return _store


def ensure_env_file() -> bool:
    """Создать ``.env`` с умолчаниями схемы, если файла ещё нет."""
    ensure_runtime_dirs()
    return _store.ensure_file()


def read_env_file(path: Optional[Path] = None) -> Dict[str, str]:
    """Прочитать ``.env`` как словарь (без изменения окружения)."""
    return _store.read(path)


def load_env(path: Optional[Path] = None) -> None:
    """Подгрузить ``.env`` в ``os.environ`` (не перезатирая уже заданные env)."""
    _store.load(path)


def save_settings(updates: Dict[str, str], path: Optional[Path] = None) -> List[str]:
    """Сохранить настройки в ``.env`` и применить их в текущем процессе.

    Возвращает список ключей, значения которых реально изменились.
    """
    return _store.save(updates, path=path, ordered_keys=DEFAULTS.keys())


def get_setting(key: str, default: Optional[str] = None) -> str:
    """Текущее значение настройки: env → значение по умолчанию."""
    return _store.get(key, default)


def env_flag(key: str, default: str = "0") -> bool:
    """Прочитать булеву настройку из env."""
    return _store.flag(key, default)


def read_api_key() -> str:
    """Ключ внешней LLM: из окружения/``.env``, иначе из ``~/.opencode-token``."""
    key = get_setting("LLM_EXTERNAL_API_KEY").strip()
    if key:
        return key
    try:
        if TOKEN_PATH.exists():
            return TOKEN_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def read_deepseek_api_key() -> str:
    """Ключ DeepSeek: .env/окружение → ~/.deepseek-token."""
    key = (
        get_setting("LLM_DEEPSEEK_API_KEY").strip()
        or os.environ.get("DEEPSEEK_API_KEY", "").strip()
    )
    if key:
        return key
    try:
        if DEEPSEEK_TOKEN_PATH.exists():
            return DEEPSEEK_TOKEN_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def saved_models() -> List[str]:
    """Список сохранённых названий моделей (для выпадающего списка в UI)."""
    raw = get_setting("LLM_MODELS")
    try:
        items = json.loads(raw) if raw else []
        if isinstance(items, list):
            return [str(x) for x in items if str(x).strip()]
    except json.JSONDecodeError:
        pass
    return [DEFAULT_EXTERNAL_MODEL]


# Загружаем .env сразу при импорте модуля.
load_env()


__all__ = [
    "DEFAULT_EXTERNAL_MODEL",
    "DEFAULTS",
    "ENV_PATH",
    "ensure_env_file",
    "INDEX_AFFECTING_KEYS",
    "ROOT",
    "SETTINGS",
    "TOKEN_PATH",
    "env_flag",
    "get_setting",
    "get_settings_store",
    "load_env",
    "read_api_key",
    "read_deepseek_api_key",
    "read_env_file",
    "save_settings",
    "saved_models",
]
