"""Парсер вызовов модуля ``logging`` (и любых logger-объектов) через AST.

Поддерживаются варианты:
- ``logging.error(...)``, ``logger.warning(...)``, ``self.logger.info(...)``,
  ``self._logger.exception(...)``, ``log.debug(...)``, ``LOGGER.critical(...)``;
- ``logging.log(level, ...)``;
- ``warn`` → WARNING, ``fatal`` → CRITICAL, ``exception`` → ERROR.
"""

from __future__ import annotations

import ast
from typing import List, Optional, Tuple

from .base import LogSourceParser, LogTemplate, extract_template

# имя метода → уровень
_METHOD_LEVELS = {
    "debug": "DEBUG",
    "info": "INFO",
    "warning": "WARNING",
    "warn": "WARNING",
    "error": "ERROR",
    "exception": "ERROR",
    "critical": "CRITICAL",
    "fatal": "CRITICAL",
    "log": "LOG",
}
_LEVEL_NAMES = {
    "debug": "DEBUG",
    "info": "INFO",
    "warning": "WARNING",
    "warn": "WARNING",
    "error": "ERROR",
    "exception": "ERROR",
    "critical": "CRITICAL",
    "fatal": "CRITICAL",
}


def _receiver_names(node: ast.AST) -> List[str]:
    """Собрать имена в цепочке получателя вызова (``self.logger`` → [self, logger])."""
    names: List[str] = []
    cur = node
    while isinstance(cur, ast.Attribute):
        names.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        names.append(cur.id)
    return names


def _looks_like_logger(node: ast.AST) -> bool:
    """Похож ли получатель метода на logger/logging (по имени в цепочке)."""
    names = _receiver_names(node)
    if not names:
        return False
    return any("log" in name.lower() for name in names)


def _literal_level(node: Optional[ast.AST]) -> str:
    """Определить уровень из аргумента ``logging.log(level, msg)``."""
    if node is None:
        return "INFO"
    name: Optional[str] = None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        name = node.value
    elif isinstance(node, ast.Attribute):
        name = node.attr
    elif isinstance(node, ast.Name):
        name = node.id
    if not name:
        return "INFO"
    low = name.strip().lower()
    for suffix, level in _LEVEL_NAMES.items():
        if low == suffix or low.endswith("." + suffix):
            return level
    return "INFO"


class PythonLoggingParser(LogSourceParser):
    """Извлекает шаблоны из вызовов ``logging.*`` / ``logger.*`` / ``self.logger.*``."""

    name = "python_logging"
    title = "Python logging (logging.*, logger.*, self.logger.*)"
    description = (
        "AST-разбор вызовов logging/logger в .py-файлах: литералы, f-строки, "
        "% и .format шаблоны. Поддерживаются все уровни и logging.exception."
    )

    def scan_text(self, text: str, file: str) -> List[LogTemplate]:
        tree = ast.parse(text, filename=file)
        templates, _skipped = self.scan_ast(tree, file)
        return templates

    def scan_ast(self, tree: ast.AST, file: str) -> Tuple[List[LogTemplate], int]:
        templates: List[LogTemplate] = []
        skipped = 0
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute):
                continue
            method = func.attr.lower()
            if method not in _METHOD_LEVELS:
                continue
            if not _looks_like_logger(func.value):
                continue

            if method == "log":
                msg_node = node.args[1] if len(node.args) > 1 else None
                level = _literal_level(node.args[0] if node.args else None)
            else:
                msg_node = node.args[0] if node.args else None
                level = _METHOD_LEVELS[method]

            if msg_node is None:
                skipped += 1
                continue
            template = extract_template(msg_node)
            if not template:
                skipped += 1
                continue

            receiver = ".".join(reversed(_receiver_names(func.value)))
            templates.append(
                LogTemplate(
                    level=level,
                    message=template,
                    file=file,
                    line=getattr(node, "lineno", 0),
                    logger=receiver,
                )
            )
        return templates, skipped
