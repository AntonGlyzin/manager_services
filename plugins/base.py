"""Базовые классы системы плагинов (расширяемый функционал админки).

Плагин — класс-наследник ``Plugin`` с описанием параметров и методом ``run``.
Файлы плагинов лежат в пакете ``plugins/`` и подхватываются автоматически
(см. ``plugins/__init__.py``). Чтобы добавить новую возможность (например,
новый скрипт из ``scripts/``), достаточно положить файл в ``plugins/``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from app_paths import APP_DIR

ROOT = APP_DIR

ProgressFn = Callable[[float, str], None]  # (0..100, сообщение)


@dataclass
class PluginParam:
    """Описание одного параметра плагина (для формы в интерфейсе)."""

    name: str
    label: str
    type: str = "str"  # str | text | int | float | bool | select
    default: Any = None
    required: bool = False
    help: str = ""
    options: List[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "type": self.type,
            "default": self.default,
            "required": self.required,
            "help": self.help,
            "options": self.options,
        }


@dataclass
class PluginContext:
    """Что доступно плагину: пути, перезапуск воркера, сброс кэша RAG."""

    root: Path = ROOT
    knowledge_dir: Path = ROOT / "knowledge"
    data_dir: Path = ROOT / "data"
    invalidate_rag: Optional[Callable[[], None]] = None
    restart_worker: Optional[Callable[[], dict]] = None

    def restart_ai_worker(self) -> dict:
        """Перезапустить AI Worker (если колбэк не задан — вернуть заглушку)."""
        if self.restart_worker is None:
            return {"ok": False, "detail": "restart_worker не настроен"}
        return self.restart_worker()

    def invalidate_rag_cache(self) -> None:
        """Сбросить кэш загруженного RAG-индекса."""
        if self.invalidate_rag is not None:
            self.invalidate_rag()


# Где выполняется плагин:
# - thread  — поток веб-процесса (лёгкие операции, быстрый старт);
# - process — постоянный plugin_worker (CPU-тяжёлые: RAG/модели);
# - service — долгоживущий managed-процесс (зарезервировано, не через /run).
PLUGIN_EXECUTION_MODES = ("thread", "process", "service")


class Plugin(ABC):
    """Базовый класс плагина."""

    name: str = ""
    title: str = ""
    description: str = ""
    category: str = "general"
    execution: str = "thread"
    # Для execution="process": после успешного запуска менеджер сам
    # сбросит кэш RAG и перезапустит AI Worker (колбэки ctx в воркере недоступны).
    invalidate_rag_after: bool = False
    restart_worker_after: bool = False
    # ключ блокировки по умолчанию — имя плагина; для задач по сервису можно
    # переопределить через метод lock_key_for(params)
    params: List[PluginParam] = []

    @classmethod
    def lock_key_for(cls, params: Dict[str, Any]) -> str:
        """Ключ блокировки для конкретного запуска (защита от дублей)."""
        return cls.name

    @abstractmethod
    def run(
        self,
        ctx: PluginContext,
        params: Dict[str, Any],
        progress: ProgressFn,
    ) -> Any:
        """Выполнить плагин; вернуть результат (JSON-сериализуемый)."""

    @classmethod
    def coerce_params(cls, raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Проверить и привести параметры из JSON/формы к нужным типам."""
        raw = raw or {}
        result: Dict[str, Any] = {}
        for spec in cls.params:
            value = raw.get(spec.name, spec.default)
            if value is None or value == "":
                if spec.required:
                    raise ValueError(f"не заполнен обязательный параметр: {spec.label}")
                result[spec.name] = spec.default
                continue
            try:
                if spec.type == "int":
                    value = int(value)
                elif spec.type == "float":
                    value = float(value)
                elif spec.type == "bool":
                    if isinstance(value, str):
                        value = value.strip().lower() in ("1", "true", "yes", "on")
                    else:
                        value = bool(value)
                elif spec.type == "select":
                    allowed = {
                        str(opt.get("value", opt.get("name")))
                        for opt in spec.options
                    }
                    if allowed and str(value) not in allowed:
                        raise ValueError(
                            f"недопустимое значение {value!r} для «{spec.label}»"
                        )
                    value = str(value)
                else:
                    value = str(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"некорректный параметр «{spec.label}»: {exc}"
                ) from exc
            result[spec.name] = value
        return result

    @classmethod
    def metadata(cls) -> dict:
        """Описание плагина для веб-интерфейса."""
        return {
            "name": cls.name,
            "title": cls.title,
            "description": cls.description,
            "category": cls.category,
            "execution": cls.execution,
            "params": [p.to_dict() for p in cls.params],
        }
