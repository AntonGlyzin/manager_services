"""Автоподключение инструментов агента из встроенных и внешних папок.

Встроенные инструменты лежат по одному классу в ``ai/tools/*.py``. Кроме
того, при старте сканируются внешние каталоги (рядом с exe/проектом):
``ai_tools/`` и ``ai/tools/`` — пользователь может положить туда свой файл
с наследником ``AgentTool`` (один инструмент — один файл).
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import sys
from pathlib import Path
from typing import Dict, List, Optional, Type

from app_paths import AI_TOOLS_DIR, APP_DIR

from .base import AgentTool, ToolContext

# Порядок встроенных модулей (стабильный каталог для UI).
_BUILTIN_MODULES = (
    "get_service_status",
    "get_recent_logs",
    "get_restart_history",
    "search_similar_incidents",
    "restart_service",
)

_REGISTRY: Dict[str, Type[AgentTool]] = {}
_LOADED = False
_EXTERNAL_COUNTER = 0


def _external_tool_dirs() -> List[Path]:
    """Внешние каталоги инструментов (без дублей встроенного пакета)."""
    package_dir = Path(__file__).resolve().parent
    candidates = [
        AI_TOOLS_DIR,
        APP_DIR / "ai" / "tools",
        Path.cwd() / "ai_tools",
    ]
    result: List[Path] = []
    seen = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not path.is_dir():
            continue
        # в исходниках APP_DIR/ai/tools == встроенный пакет — не сканируем дважды
        if resolved == package_dir.resolve():
            continue
        seen.add(resolved)
        result.append(path)
    return result


def _register_from_module(module, *, source: str) -> None:
    for _name, obj in inspect.getmembers(module, inspect.isclass):
        if (
            issubclass(obj, AgentTool)
            and obj is not AgentTool
            and obj.__module__ == module.__name__
            and getattr(obj, "name", "")
            and not getattr(obj, "_abstract", False)
            and obj is not AgentTool
        ):
            # абстрактные наследники без run пропускаем
            if getattr(obj, "__abstractmethods__", None):
                continue
            # Внешние инструменты по умолчанию изолируем в отдельном процессе,
            # чтобы зависший/тяжёлый код не блокировал event loop AI Worker.
            if source.startswith("external:"):
                obj._tool_file = source.split(":", 1)[1]
                if "isolation" not in obj.__dict__:
                    obj.isolation = "process"
            _REGISTRY[obj.name] = obj


def _load_builtin() -> None:
    for mod_name in _BUILTIN_MODULES:
        try:
            module = importlib.import_module(f"{__package__}.{mod_name}")
        except Exception as exc:  # noqa: BLE001 — повреждённый файл не роняет старт
            print(f"[tools] не удалось загрузить встроенный инструмент {mod_name}: {exc}")
            continue
        _register_from_module(module, source="builtin")


def _load_external() -> None:
    global _EXTERNAL_COUNTER
    for directory in _external_tool_dirs():
        for path in sorted(directory.glob("*.py")):
            if path.name.startswith("_") or path.stem == "base":
                continue
            _EXTERNAL_COUNTER += 1
            mod_name = f"external_ai_tool_{_EXTERNAL_COUNTER}_{path.stem}"
            try:
                spec = importlib.util.spec_from_file_location(mod_name, path)
                if spec is None or spec.loader is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = module
                spec.loader.exec_module(module)
            except Exception as exc:  # noqa: BLE001 — пользовательский файл не должен ронять старт
                print(f"[tools] не удалось загрузить {path.name} из {directory}: {exc}")
                continue
            before = set(_REGISTRY)
            _register_from_module(module, source=f"external:{path}")
            for name in set(_REGISTRY) - before:
                print(f"[tools] подключён внешний инструмент '{name}' ({path.name})")


def discover_tools(force: bool = False) -> None:
    """Импортировать встроенные и внешние инструменты (идемпотентно)."""
    global _LOADED
    if _LOADED and not force:
        return
    _REGISTRY.clear()
    _load_builtin()
    _load_external()
    TOOL_CLASSES[:] = list(_REGISTRY.values())
    _LOADED = True


def tool_classes() -> List[Type[AgentTool]]:
    """Классы всех зарегистрированных инструментов."""
    discover_tools()
    return list(_REGISTRY.values())


# Совместимое имя для существующего кода/тестов.
TOOL_CLASSES: List[Type[AgentTool]] = []


def build_tools(ctx: ToolContext) -> dict[str, AgentTool]:
    """Собрать whitelist инструментов для данного контекста (экземпляры классов)."""
    return {cls.name: cls(ctx) for cls in tool_classes()}


def describe_tools(
    ctx: Optional[ToolContext] = None, lang: Optional[str] = "ru"
) -> list[dict]:
    """Каталог инструментов для веб-интерфейса (что есть и для чего)."""
    return [cls.metadata(ctx, lang=lang) for cls in tool_classes()]
