"""Автоподключение плагинов: встроенные + внешние каталоги рядом с exe/проектом.

Каждый модуль пакета (кроме ``base`` и служебных, начинающихся с ``_``)
сканируется на классы-наследники ``Plugin``; они попадают в реестр по
атрибуту ``name``. Дополнительно при старте сканируются внешние каталоги
``plugins/`` рядом с приложением/exe (и в текущем каталоге) — пользователь
может положить туда свой файл с классом плагина (один плагин — один файл).
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import pkgutil
from pathlib import Path
from typing import Dict, List, Optional, Type

from app_paths import APP_DIR, PLUGINS_DIR

from .base import Plugin, PluginContext, PluginParam

_REGISTRY: Dict[str, Type[Plugin]] = {}
_loaded = False
_EXTERNAL_COUNTER = 0
# Встроенные модули плагинов: запасной список для frozen-exe, где
# pkgutil.iter_modules не видит модули внутри PYZ-архива.
_BUILTIN_MODULES = (
    "collect_logs",
    "rag_index",
    "rag_search",
    "rag_eval",
    "llm_check",
)


def _external_plugin_dirs() -> List[Path]:
    """Внешние каталоги плагинов (без дублей встроенного пакета)."""
    package_dir = Path(__file__).resolve().parent
    candidates = [PLUGINS_DIR, Path.cwd() / "plugins"]
    result: List[Path] = []
    seen = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not path.is_dir():
            continue
        if resolved == package_dir.resolve():
            continue
        seen.add(resolved)
        result.append(path)
    return result


def _register_module(module) -> None:
    for _name, obj in inspect.getmembers(module, inspect.isclass):
        if (
            issubclass(obj, Plugin)
            and obj is not Plugin
            and obj.__module__ == module.__name__
            and getattr(obj, "name", "")
            and not getattr(obj, "__abstractmethods__", None)
        ):
            _REGISTRY[obj.name] = obj


def _load_builtin() -> None:
    package_path = [str(Path(__file__).resolve().parent)]
    names = [
        info.name
        for info in pkgutil.iter_modules(package_path)
        if not info.name.startswith("_") and info.name not in ("base", "registry")
    ]
    if not names:
        names = list(_BUILTIN_MODULES)
    for mod_name in names:
        try:
            module = importlib.import_module(f"{__name__}.{mod_name}")
        except Exception as exc:  # noqa: BLE001 — один плагин не должен ронять старт
            print(f"[plugins] не удалось загрузить встроенный плагин {mod_name}: {exc}")
            continue
        _register_module(module)


def _load_external() -> None:
    global _EXTERNAL_COUNTER
    for directory in _external_plugin_dirs():
        for path in sorted(directory.glob("*.py")):
            if path.name.startswith("_") or path.stem == "base":
                continue
            _EXTERNAL_COUNTER += 1
            mod_name = f"external_plugin_{_EXTERNAL_COUNTER}_{path.stem}"
            try:
                spec = importlib.util.spec_from_file_location(mod_name, path)
                if spec is None or spec.loader is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            except Exception as exc:  # noqa: BLE001 — файл пользователя не должен ронять старт
                print(f"[plugins] не удалось загрузить {path.name} из {directory}: {exc}")
                continue
            before = set(_REGISTRY)
            _register_module(module)
            for name in set(_REGISTRY) - before:
                print(f"[plugins] подключён внешний плагин '{name}' ({path.name})")


def discover_plugins(force: bool = False) -> None:
    """Импортировать встроенные и внешние плагины (идемпотентно)."""
    global _loaded
    if _loaded and not force:
        return
    _REGISTRY.clear()
    _load_builtin()
    _load_external()
    _loaded = True


def list_plugins() -> List[dict]:
    """Метаданные всех зарегистрированных плагинов."""
    discover_plugins()
    return [cls.metadata() for cls in _REGISTRY.values()]


def get_plugin_class(name: str) -> Optional[Type[Plugin]]:
    """Класс плагина по имени или None."""
    discover_plugins()
    return _REGISTRY.get(name)


def get_plugin(name: str) -> Optional[Plugin]:
    """Экземпляр плагина по имени или None."""
    cls = get_plugin_class(name)
    return cls() if cls else None


def plugin_names() -> List[str]:
    """Имена зарегистрированных плагинов."""
    discover_plugins()
    return list(_REGISTRY)


__all__ = [
    "Plugin",
    "PluginContext",
    "PluginParam",
    "discover_plugins",
    "get_plugin",
    "get_plugin_class",
    "list_plugins",
    "plugin_names",
]
