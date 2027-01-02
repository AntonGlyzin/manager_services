"""Работа со знаниями сервиса: файлы в ``knowledge/<service>/`` и подсказки.

Чистые функции без зависимости от FastAPI: читают базу знаний и встроенные
пресеты инцидентов, возвращают данные для API/интерфейса.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

from ai.presets import INCIDENT_PRESETS, PRESET_TITLES
from logscan.collector import safe_service_dir
from rag.config import RagConfig

# Строки автосгенерированного markdown: "- **ERROR** `шаблон` — строка N".
_LOGS_TEMPLATE_RE = re.compile(
    r"^\s*-\s+\*\*(DEBUG|INFO|WARNING|ERROR|CRITICAL)\*\*\s+`(.+?)`",
    re.MULTILINE,
)
_LEVEL_PRIORITY = {"CRITICAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3, "DEBUG": 4}


def service_knowledge_dir(service_name: str, knowledge_dir: Path | None = None) -> Path:
    """Безопасный путь к каталогу знаний сервиса."""
    root = knowledge_dir if knowledge_dir is not None else RagConfig().knowledge_dir
    return safe_service_dir(root, service_name)


def save_incident_knowledge(
    service_name: str,
    incident_id: int,
    summary: str,
    root_cause: str | None,
    recommendation: str | None,
) -> str:
    """Сохранить санитизированную заметку об инциденте в knowledge/ (без реиндекса)."""
    from rag.config import RagConfig
    from rag.incident_notes import append_incident_note

    path = append_incident_note(
        service_name=service_name,
        incident_id=incident_id,
        summary=summary,
        root_cause=root_cause,
        recommendation=recommendation,
        knowledge_dir=RagConfig().knowledge_dir,
    )
    return str(path)


def knowledge_info(service_name: str) -> dict:
    """Сведения о файлах знаний сервиса в knowledge/<service>/."""
    svc_dir = service_knowledge_dir(service_name)
    files: List[str] = []
    if svc_dir.exists():
        files = sorted(p.name for p in svc_dir.glob("*.md"))
    return {"knowledge_dir": str(svc_dir), "knowledge_files": files}


def knowledge_templates(service_name: str, limit: int = 8) -> List[tuple]:
    """Извлечь (уровень, шаблон) из knowledge/<service>/*_logs.md для подсказок."""
    svc_dir = service_knowledge_dir(service_name)
    if not svc_dir.exists():
        return []
    found: List[tuple] = []
    seen = set()
    for path in sorted(svc_dir.glob("*_logs.md")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for match in _LOGS_TEMPLATE_RE.finditer(text):
            level, message = match.group(1).upper(), match.group(2).strip()
            if not message or (level, message) in seen:
                continue
            seen.add((level, message))
            found.append((level, message))
    found.sort(key=lambda item: (_LEVEL_PRIORITY.get(item[0], 9), item[1]))
    return found[:limit]


def incident_suggestions(service_name: str) -> List[dict]:
    """Подсказки для тестового инцидента по сервису.

    Базовые сценарии доступны всегда и не зависят от имени сервиса (имя
    демо-сервиса в сводке заменяется на выбранный сервис); дополнительно —
    шаблоны логов, собранные из кода сервиса в knowledge/<service>/.
    """
    suggestions: List[dict] = []
    for key, (svc_name, summary) in INCIDENT_PRESETS.items():
        adapted = (
            summary.replace(svc_name, service_name)
            if svc_name and svc_name != service_name
            else summary
        )
        suggestions.append(
            {
                "key": key,
                "title": PRESET_TITLES.get(key, key),
                "summary": adapted,
            }
        )
    for level, message in knowledge_templates(service_name):
        short = message if len(message) <= 90 else message[:89] + "…"
        suggestions.append(
            {
                "title": f"{level}: {short}",
                "summary": (
                    f"В логах сервиса {service_name} появляются сообщения уровня "
                    f"{level}: {message}. Определи причину и что делать."
                ),
            }
        )
    if not suggestions:
        suggestions.append(
            {
                "title": "Общая проверка сервиса",
                "summary": (
                    f"Проверка сервиса {service_name}: в логах обнаружены ошибки, "
                    "требуется анализ причины и рекомендации."
                ),
            }
        )
    return suggestions
