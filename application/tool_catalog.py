"""Прикладной сервис каталога инструментов агента (для API и страницы /tools)."""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ai.tools import ToolContext, describe_tools, tool_classes
from app_config import get_settings_store
from domain.errors import NotFoundError, ValidationError
from settings.store import SettingsStore

_INT_RE = re.compile(r"[+-]?\d+")


def _load_rag():
    """Лениво загрузить RAG-конвейер для ручного запуска инструмента."""
    try:
        from rag.cache import get_pipeline
        from rag.config import RagConfig

        return get_pipeline(RagConfig())
    except Exception as exc:  # noqa: BLE001 — RAG может быть не собран/недоступен
        print(f"[tools] RAG недоступен: {exc}")
        return None


def _param_type(prop: dict) -> str:
    """Основной тип параметра из JSON-схемы (``["string", "null"]`` → ``string``)."""
    ptype = prop.get("type") or "string"
    if isinstance(ptype, list):
        for item in ptype:
            if item != "null":
                return str(item)
        return "string"
    return str(ptype)


def _coerce_value(name: str, prop: dict, value: Any) -> Any:
    """Привести значение из формы/API к типу из JSON-схемы инструмента."""
    ptype = _param_type(prop)
    if ptype == "string":
        if isinstance(value, str):
            result: Any = value
        elif isinstance(value, (int, float, bool)):
            result = str(value)
        else:
            raise ValidationError(f"параметр '{name}': ожидается строка")
    elif ptype == "integer":
        if isinstance(value, bool):
            raise ValidationError(f"параметр '{name}': ожидается целое число")
        if isinstance(value, int):
            result = value
        elif isinstance(value, float) and value.is_integer():
            result = int(value)
        elif isinstance(value, str) and _INT_RE.fullmatch(value.strip()):
            result = int(value.strip())
        else:
            raise ValidationError(f"параметр '{name}': ожидается целое число")
    elif ptype == "number":
        if isinstance(value, bool):
            raise ValidationError(f"параметр '{name}': ожидается число")
        try:
            result = float(value)
        except (TypeError, ValueError):
            raise ValidationError(f"параметр '{name}': ожидается число") from None
        if not math.isfinite(result):
            raise ValidationError(f"параметр '{name}': ожидается конечное число")
    elif ptype == "boolean":
        if isinstance(value, bool):
            result = value
        elif isinstance(value, (int, float)) and value in (0, 1):
            result = bool(value)
        elif isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "1", "yes", "on"):
                result = True
            elif low in ("false", "0", "no", "off", ""):
                result = False
            else:
                raise ValidationError(f"параметр '{name}': ожидается true/false")
        else:
            raise ValidationError(f"параметр '{name}': ожидается true/false")
    elif ptype in ("array", "object"):
        expected = list if ptype == "array" else dict
        result = value
        if isinstance(value, str):
            try:
                result = json.loads(value)
            except ValueError:
                raise ValidationError(
                    f"параметр '{name}': некорректный JSON"
                ) from None
        if not isinstance(result, expected):
            label = "массив" if ptype == "array" else "объект"
            raise ValidationError(f"параметр '{name}': ожидается {label}")
    else:
        result = value
    enum = prop.get("enum")
    if enum and result not in enum:
        allowed = ", ".join(str(item) for item in enum)
        raise ValidationError(f"параметр '{name}': допустимые значения: {allowed}")
    return result


def _validate_params(cls, params: Optional[dict]) -> Dict[str, Any]:
    """Проверить и нормализовать параметры инструмента по его JSON-схеме."""
    schema = getattr(cls, "parameters", None) or {}
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    raw = params if isinstance(params, dict) else {}
    unknown = sorted(set(raw) - set(properties))
    if unknown:
        raise ValidationError(f"неизвестные параметры: {', '.join(unknown)}")
    kwargs: Dict[str, Any] = {}
    for name, prop in properties.items():
        prop = prop or {}
        value = raw.get(name)
        if value is None or (isinstance(value, str) and value == "" and _param_type(prop) != "string"):
            if "default" in prop:
                kwargs[name] = prop["default"]
            continue
        if isinstance(value, str) and value == "" and "default" in prop and name not in required:
            kwargs[name] = prop["default"]
            continue
        kwargs[name] = _coerce_value(name, prop, value)
    missing = [name for name in properties if name in required and name not in kwargs]
    if missing:
        raise ValidationError(f"не заполнены обязательные параметры: {', '.join(missing)}")
    return kwargs


class ToolCatalog:
    """Каталог инструментов с учётом текущих разрешений (restart_service)."""

    def __init__(self, settings_store: Optional[SettingsStore] = None) -> None:
        self.store = settings_store if settings_store is not None else get_settings_store()

    def allow_restart(self) -> bool:
        return self.store.flag("ALLOW_RESTART", "0")

    def list_tools(self, lang: Optional[str] = "ru") -> List[dict]:
        allow_restart = self.allow_restart()
        items = describe_tools(None, lang=lang)
        for item in items:
            if item["name"] == "restart_service":
                item["enabled"] = allow_restart
        return items

    def page_context(self, lang: Optional[str] = "ru") -> dict:
        """Контекст для страницы /tools."""
        tools = self.list_tools(lang)
        return {
            "tools": tools,
            "tools_count": len(tools),
            "allow_restart": self.allow_restart(),
        }

    def _tool_class(self, name: str):
        for cls in tool_classes():
            if cls.name == name:
                return cls
        raise NotFoundError(f"инструмент '{name}' не найден")

    async def run_tool(self, name: str, params: Optional[dict], session) -> dict:
        """Выполнить инструмент вручную (кнопка/форма на /tools, API).

        Те же ограничения, что у агента: выключенный инструмент не выполняется,
        таймаут ``TOOL_CALL_TIMEOUT``, внешние ``isolation=process`` — в
        отдельном процессе. Ошибки выполнения возвращаются как ``ok: false``.
        """
        from ai.config import AiConfig
        from ai.agent import _call_tool

        cls = self._tool_class(name)
        ctx = ToolContext(
            session=session,
            logs_dir=Path(AiConfig().logs_dir),
            rag=None,
            allow_restart=self.allow_restart(),
        )
        if not cls.enabled(ctx):
            raise ValidationError(f"инструмент '{name}' выключен в настройках")
        kwargs = _validate_params(cls, params)
        if getattr(cls, "requires_rag", False) and getattr(cls, "isolation", "inprocess") != "process":
            ctx.rag = await asyncio.to_thread(_load_rag)
        tool = cls(ctx)
        timeout = max(0.0, float(self.store.get_float("TOOL_CALL_TIMEOUT", 60)))
        started = time.perf_counter()
        try:
            output = await _call_tool(tool, name, kwargs, timeout or None)
        except asyncio.TimeoutError:
            return {
                "tool": name,
                "ok": False,
                "error": f"превышен таймаут выполнения ({timeout:g} с)",
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        except Exception as exc:  # noqa: BLE001 — ошибку инструмента показываем пользователю
            return {
                "tool": name,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        if not isinstance(output, str):
            output = json.dumps(output, ensure_ascii=False, default=str)
        parsed = None
        try:
            parsed = json.loads(output)
        except (TypeError, ValueError):
            parsed = None
        return {
            "tool": name,
            "ok": True,
            "output": output,
            "result": parsed,
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }
