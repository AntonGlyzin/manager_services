"""Пути приложения: исходники vs замороженный exe, ресурсы и рабочие каталоги.

- ``APP_DIR`` — рабочий корень: каталог проекта в исходниках или каталог
  рядом с exe в сборке. Здесь лежат ``.env``, ``data/``, ``logs/``,
  ``knowledge/``, ``plugins/``, ``ai_tools/``, ``tools/`` (бинарники).
- ``RESOURCE_DIR`` — ресурсы, упакованные в сборку (шаблоны, supervisor,
  встроенные плагины/инструменты): ``_MEIPASS`` в PyInstaller, иначе корень
  проекта.
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """Запущено ли приложение как собранный exe (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def _app_dir() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _resource_dir() -> Path:
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", _app_dir()))
    return Path(__file__).resolve().parent


APP_DIR = _app_dir()
RESOURCE_DIR = _resource_dir()
DATA_DIR = APP_DIR / "data"
LOGS_DIR = APP_DIR / "logs"
KNOWLEDGE_DIR = APP_DIR / "knowledge"
PLUGINS_DIR = APP_DIR / "plugins"
AI_TOOLS_DIR = APP_DIR / "ai_tools"
TOOLS_DIR = APP_DIR / "tools"  # бинарники llama.cpp/prometheus
MODELS_DIR = APP_DIR / "models"  # локальные .gguf модели (llama-server)
SUPERVISOR_DIR = RESOURCE_DIR / "supervisor"


def resolve_app_path(value, default=None) -> Path:
    """Разрешить путь относительно корня приложения (относительные — от APP_DIR)."""
    raw = str(value or "").strip()
    if not raw:
        if default is None:
            return APP_DIR
        raw = str(default)
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = APP_DIR / path
    return path


def ensure_runtime_dirs() -> None:
    """Создать рабочие каталоги рядом с приложением/exe (если их нет)."""
    for path in (
        APP_DIR,
        DATA_DIR,
        DATA_DIR / "index",
        LOGS_DIR,
        LOGS_DIR / "dumps",
        KNOWLEDGE_DIR,
        PLUGINS_DIR,
        AI_TOOLS_DIR,
        TOOLS_DIR,
        MODELS_DIR,
    ):
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


__all__ = [
    "resolve_app_path",
    "AI_TOOLS_DIR",
    "APP_DIR",
    "DATA_DIR",
    "KNOWLEDGE_DIR",
    "LOGS_DIR",
    "MODELS_DIR",
    "PLUGINS_DIR",
    "RESOURCE_DIR",
    "SUPERVISOR_DIR",
    "TOOLS_DIR",
    "ensure_runtime_dirs",
    "is_frozen",
]
