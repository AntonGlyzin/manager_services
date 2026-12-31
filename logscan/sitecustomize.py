"""Парсер сервисов, логи которых оборачивает ``supervisor/sitecustomize.py``.

Такие сервисы пишут plain-text в stdout/stderr (``print``,
``sys.stdout.write``, ``sys.stderr.write``) или описывают сценарии в списках
вида ``SCENARIOS = [(вес, "ERROR", "шаблон"), ...]`` (как демо-сервисы).
Уровень определяется по тексту сообщения — той же логикой, что и в
``sitecustomize._guess_level``.
"""

from __future__ import annotations

import ast
import re
from typing import List, Optional, Tuple

from .base import LogSourceParser, LogTemplate, extract_template

_LEVEL_MAP = {
    "CRITICAL": "CRITICAL", "FATAL": "CRITICAL",
    "ERROR": "ERROR", "ERR": "ERROR", "EXCEPTION": "ERROR",
    "FAIL": "ERROR", "FAILED": "ERROR", "TRACEBACK": "ERROR",
    "WARNING": "WARNING", "WARN": "WARNING",
    "INFO": "INFO", "NOTICE": "INFO",
    "DEBUG": "DEBUG", "TRACE": "DEBUG",
}
_SEVERITY = {"CRITICAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3, "DEBUG": 4}
_TOKEN_RE = re.compile(
    r"\b(" + "|".join(sorted(_LEVEL_MAP, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)


def guess_level(message: str, default: str = "INFO") -> str:
    """Вывести уровень из текста шаблона (аналог sitecustomize)."""
    matches = list(_TOKEN_RE.finditer(message))
    if matches:
        best = min(
            matches,
            key=lambda m: (m.start(), _SEVERITY[_LEVEL_MAP[m.group(1).upper()]]),
        )
        return _LEVEL_MAP[best.group(1).upper()]
    return default


def _is_std_stream_write(func: ast.AST) -> Optional[str]:
    """``sys.stdout.write`` / ``stdout.write`` → 'stdout', stderr → 'stderr'."""
    if not isinstance(func, ast.Attribute) or func.attr != "write":
        return None
    names = []
    cur: ast.AST = func.value
    while isinstance(cur, ast.Attribute):
        names.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        names.append(cur.id)
    joined = ".".join(names)
    if "stderr" in joined:
        return "stderr"
    if "stdout" in joined:
        return "stdout"
    return None


class SitecustomizeParser(LogSourceParser):
    """Шаблоны из print/write и сценариев демо-сервисов (plain-text)."""

    name = "sitecustomize"
    title = "sitecustomize / plain-text (print, stdout/stderr, SCENARIOS)"
    description = (
        "Сервис пишет plain-text в stdout/stderr, JSONL-обёртку делает "
        "supervisor/sitecustomize.py. Шаблоны берутся из print/write и "
        "списков сценариев вида [(вес, 'ERROR', 'шаблон'), ...]."
    )

    def scan_text(self, text: str, file: str) -> List[LogTemplate]:
        tree = ast.parse(text, filename=file)
        templates, _skipped = self.scan_ast(tree, file)
        return templates

    def scan_ast(self, tree: ast.AST, file: str) -> Tuple[List[LogTemplate], int]:
        templates: List[LogTemplate] = []
        skipped = 0

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                level: Optional[str] = None
                msg_node: Optional[ast.AST] = None
                if isinstance(func, ast.Name) and func.id == "print":
                    msg_node = node.args[0] if node.args else None
                else:
                    stream = _is_std_stream_write(func)
                    if stream is not None:
                        msg_node = node.args[0] if node.args else None
                        level = "WARNING" if stream == "stderr" else "INFO"
                if msg_node is None:
                    continue
                template = extract_template(msg_node)
                if not template:
                    skipped += 1
                    continue
                templates.append(
                    LogTemplate(
                        level=level or guess_level(template),
                        message=template,
                        file=file,
                        line=getattr(node, "lineno", 0),
                        logger="stdout/stderr",
                    )
                )

            # Сценарии демо-сервисов: SCENARIOS = [(вес, "LEVEL", "шаблон"), ...]
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                target_names = [t.id for t in targets if isinstance(t, ast.Name)]
                if not any("SCENARIO" in name.upper() for name in target_names):
                    continue
                value = node.value
                if not isinstance(value, (ast.List, ast.Tuple)):
                    continue
                for item in value.elts:
                    if not isinstance(item, (ast.Tuple, ast.List)) or len(item.elts) < 3:
                        continue
                    level_node, msg_node = item.elts[1], item.elts[2]
                    if not (
                        isinstance(level_node, ast.Constant)
                        and isinstance(level_node.value, str)
                    ):
                        continue
                    template = extract_template(msg_node)
                    if not template:
                        skipped += 1
                        continue
                    templates.append(
                        LogTemplate(
                            level=level_node.value.upper(),
                            message=template,
                            file=file,
                            line=getattr(item, "lineno", 0),
                            logger="scenario",
                        )
                    )
        return templates, skipped
