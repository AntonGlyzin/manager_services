"""Сбор шаблонов логов из исходного кода сервисов.

Каждый тип логирования — отдельный класс-парсер (``LogSourceParser``).
Реестр ``LOG_PARSERS`` расширяемый: новый формат логирования добавляется
классом-наследником и записью в реестре, без правки сборщика и веб-слоя.
"""

from __future__ import annotations

from typing import Dict, List, Type

from .base import (
    LogSourceParser,
    LogTemplate,
    ScanResult,
    extract_template,
)
from .collector import (
    collect_service_logs,
    iter_python_files,
    render_markdown,
    safe_service_dir,
    write_service_logs,
)
from .python_logging import PythonLoggingParser
from .sitecustomize import SitecustomizeParser

# Реестр типов логирования: ключ — значение поля services.logging_type.
LOG_PARSERS: Dict[str, Type[LogSourceParser]] = {
    PythonLoggingParser.name: PythonLoggingParser,
    SitecustomizeParser.name: SitecustomizeParser,
}


class NoopParser(LogSourceParser):
    """Тип «ручной»: автосбор из кода не выполняется, только manual.md."""

    name = "custom"
    title = "Ручной / произвольный формат"
    description = (
        "Автосбор шаблонов не выполняется. Заполняйте manual.md вручную — "
        "подходит для сервисов на других языках или нестандартного логирования."
    )

    def scan_text(self, text: str, file: str) -> List[LogTemplate]:
        return []

    def scan_ast(self, tree, file: str):
        return [], 0


LOG_PARSERS[NoopParser.name] = NoopParser


def get_parser(logging_type: str) -> LogSourceParser:
    """Получить экземпляр парсера по типу логирования."""
    cls = LOG_PARSERS.get(logging_type)
    if cls is None:
        raise ValueError(
            f"неизвестный тип логирования: {logging_type!r}; "
            f"доступны: {', '.join(sorted(LOG_PARSERS))}"
        )
    return cls()


def describe_log_types() -> List[dict]:
    """Список типов логирования для интерфейса (выпадающий список)."""
    return [
        {
            "name": cls.name,
            "title": cls.title,
            "description": cls.description,
        }
        for cls in LOG_PARSERS.values()
    ]


__all__ = [
    "LOG_PARSERS",
    "LogSourceParser",
    "LogTemplate",
    "ScanResult",
    "collect_service_logs",
    "describe_log_types",
    "extract_template",
    "get_parser",
    "iter_python_files",
    "render_markdown",
    "safe_service_dir",
    "write_service_logs",
]
