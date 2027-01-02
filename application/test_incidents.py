"""Базовые тестовые инциденты: сценарии и запись ошибки в лог сервиса.

Тестовый сценарий не зависит от списка сервисов в БД: сервис сценария при
необходимости создаётся автоматически, а в ``logs/<service>.err.log``
дописывается JSONL-запись с ошибкой — её найдёт инструмент AI Worker
``get_recent_logs``.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from ai.presets import get_test_scenario, list_test_scenarios
from app_paths import LOGS_DIR
from app_validation import is_valid_service_name, safe_log_path

_write_lock = threading.Lock()

__all__ = [
    "list_test_scenarios",
    "get_test_scenario",
    "append_test_log",
    "build_test_log_record",
]


def build_test_log_record(
    service_name: str,
    level: str,
    message: str,
    *,
    incident_id: Optional[int] = None,
) -> dict:
    """Собрать JSONL-запись тестовой ошибки (локальное время, как у логов)."""
    clean_level = str(level or "ERROR").strip().upper()
    if clean_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        clean_level = "ERROR"
    record = {
        "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "level": clean_level,
        "service": service_name,
        "pid": None,
        "stream": "stderr" if clean_level in ("ERROR", "CRITICAL") else "stdout",
        "source": "test_incident",
        "msg": str(message or "").strip()[:4000],
    }
    if incident_id is not None:
        record["incident_id"] = int(incident_id)
    return record


def append_test_log(
    service_name: str,
    *,
    level: str = "ERROR",
    message: str,
    logs_dir: Optional[Path] = None,
    incident_id: Optional[int] = None,
) -> Path:
    """Дописать тестовую ошибку в ``logs/<service>.{err,out}.log`` (JSONL)."""
    if not is_valid_service_name(service_name):
        raise ValueError("некорректное имя сервиса")
    text = str(message or "").strip()
    if not text:
        raise ValueError("пустое сообщение лога")
    root = Path(logs_dir) if logs_dir is not None else LOGS_DIR
    record = build_test_log_record(
        service_name, level, text, incident_id=incident_id
    )
    stream = "err" if record["level"] in ("ERROR", "CRITICAL") else "out"
    path = safe_log_path(root, service_name, stream)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, default=str)
        with _write_lock:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError as exc:
        raise RuntimeError(f"не удалось записать тестовый лог: {exc}") from exc
    return path
