"""Append-only аудит-лог действий администратора (``data/audit.jsonl``).

Секреты в лог не пишутся: фиксируются действие, цель, имя процесса/сервиса,
изменённые ключи настроек (без значений) и результат. Ошибки записи аудита
не должны ломать основной сценарий.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app_paths import APP_DIR

ROOT = APP_DIR
AUDIT_PATH = ROOT / "data" / "audit.jsonl"
_lock = threading.Lock()


def audit_path() -> Path:
    """Текущий путь аудит-лога (удобно подменять в тестах)."""
    return AUDIT_PATH


def log_audit(action: str, /, **fields: Any) -> None:
    """Дописать запись аудита (потокобезопасно, ошибки игнорируются).

    ``action`` — позиционный-only, чтобы поля события могли иметь своё
    поле ``action`` (например, операция процесса), не конфликтуя с сигнатурой.
    """
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "action": action,
    }
    record.update(fields)
    path = audit_path()
    try:
        line = json.dumps(record, ensure_ascii=False, default=str)
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError:
        pass
