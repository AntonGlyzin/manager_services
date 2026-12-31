"""Базовые типы сборщика шаблонов логов и разбор строковых выражений AST."""

from __future__ import annotations

import ast
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class LogTemplate:
    """Найденный в исходном коде шаблон сообщения лога."""

    level: str
    message: str
    file: str
    line: int
    logger: str = ""
    occurrences: int = 1

    def key(self) -> tuple:
        return self.level, self.message


def merge_templates(templates: List[LogTemplate]) -> List[LogTemplate]:
    """Схлопнуть одинаковые шаблоны (уровень + текст), считая повторы."""
    merged: dict = {}
    order: List[tuple] = []
    for item in templates:
        key = item.key()
        if key in merged:
            merged[key].occurrences += 1
            continue
        merged[key] = item
        order.append(key)
    return [merged[key] for key in order]


@dataclass
class ScanResult:
    """Результат сканирования исходников одного сервиса."""

    service: str
    source_path: str
    logging_type: str
    templates: List[LogTemplate] = field(default_factory=list)
    files_scanned: int = 0
    files_failed: int = 0
    skipped_dynamic: int = 0
    errors: List[str] = field(default_factory=list)


class LogSourceParser(ABC):
    """Интерфейс парсера исходников для одного типа логирования."""

    name: str = ""
    title: str = ""
    description: str = ""

    @abstractmethod
    def scan_text(self, text: str, file: str) -> List[LogTemplate]:
        """Извлечь шаблоны логов из текста файла."""

    def scan_ast(self, tree: ast.AST, file: str) -> tuple[List[LogTemplate], int]:
        """Извлечь шаблоны из готового AST; вернуть (шаблоны, пропущено динамических).

        По умолчанию используется ``scan_text``; парсеры на AST переопределяют.
        """
        raise NotImplementedError


def normalize_message(text: str) -> str:
    """Схлопнуть пробелы/переводы строк и ограничить длину шаблона."""
    cleaned = " ".join(text.split())
    if len(cleaned) > 500:
        cleaned = cleaned[:499] + "…"
    return cleaned


def safe_unparse(node: ast.AST) -> str:
    """Безопасно превратить AST-узел в строку (для f-строк)."""
    try:
        return ast.unparse(node)
    except Exception:  # noqa: BLE001 — старые/битые узлы не должны ронять скан
        return "..."


def _extract_parts(node: ast.AST) -> Optional[List[str]]:
    """Разложить строковое выражение на части; None — если оно не строковое."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return [node.value]
        return None
    if isinstance(node, ast.JoinedStr):
        # f-string: литералы сохраняем, подстановки — как {expr}
        parts: List[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                parts.append("{" + safe_unparse(value.value) + "}")
            else:
                parts.append("{...}")
        return parts
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Mod):
            # 'шаблон %s' % значение — берём левую строку-шаблон
            return _extract_parts(node.left)
        if isinstance(node.op, ast.Add):
            left = _extract_parts(node.left)
            right = _extract_parts(node.right)
            if left is None and right is None:
                return None
            return (left if left is not None else ["{...}"]) + (
                right if right is not None else ["{...}"]
            )
        return None
    if isinstance(node, ast.Call):
        func = node.func
        # 'шаблон {}'.format(x) — берём строку-основу
        if isinstance(func, ast.Attribute) and func.attr == "format":
            return _extract_parts(func.value)
        return None
    return None


def extract_template(node: ast.AST) -> Optional[str]:
    """Вернуть строковый шаблон сообщения из AST-узла или None.

    Поддерживаются литералы, f-строки, ``%``-форматирование, ``.format()``
    и конкатенация строк с динамическими частями (они заменяются на ``{...}``).
    Полностью динамические выражения (например, ``logging.info(tbl_name)``)
    не извлекаются — возвращается None.
    """
    if isinstance(node, (ast.Constant, ast.JoinedStr)):
        parts = _extract_parts(node)
        if parts is None:
            return None
        template = normalize_message("".join(parts))
        return template or None
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
        parts = _extract_parts(node)
        if parts is None:
            return None
        template = normalize_message("".join(parts))
        return template or None
    if isinstance(node, ast.Call):
        parts = _extract_parts(node)
        if parts is None:
            return None
        template = normalize_message("".join(parts))
        return template or None
    return None
