"""Приём логов от push-сервисов (POST /api/services/<name>/logs)."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from app_paths import LOGS_DIR
from app_validation import is_valid_service_name, safe_log_path
from domain.errors import DomainError, ValidationError

_LEVEL_RANK = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}
_lock = threading.Lock()


def _normalize_level(raw: Any) -> str:
    """Уровень лога в канонический вид (WARN→WARNING, неизвестный→INFO)."""
    level = str(raw or "INFO").strip().upper()
    if level == "WARN":
        return "WARNING"
    if level == "FATAL":
        return "CRITICAL"
    return level if level in _LEVEL_RANK else "INFO"


class LogIngestService:
    """Дописывает присланную запись в logs/<service>.{out,err}.log (JSONL)."""

    def __init__(self, logs_dir: Optional[Path] = None, settings_store=None) -> None:
        self._logs_dir = Path(logs_dir) if logs_dir is not None else LOGS_DIR
        self._settings = settings_store

    def _min_level(self) -> str:
        store = self._settings
        if store is None:
            from app_config import get_settings_store

            store = get_settings_store()
        raw = str(store.get("PUSH_LOG_MIN_LEVEL", "ERROR") or "ERROR").strip().upper()
        if raw == "WARN":
            raw = "WARNING"
        if raw == "FATAL":
            raw = "CRITICAL"
        return raw if raw in _LEVEL_RANK else "ERROR"

    def append(self, service_name: str, entry: Dict[str, Any]) -> dict:
        if not is_valid_service_name(service_name):
            raise ValidationError("некорректное имя сервиса")
        level = _normalize_level(entry.get("level"))
        min_level = self._min_level()
        if _LEVEL_RANK[level] < _LEVEL_RANK[min_level]:
            return {
                "ok": True,
                "service": service_name,
                "file": None,
                "level": level,
                "skipped": True,
                "min_level": min_level,
            }
        raw_msg = entry.get("msg") if "msg" in entry else entry.get("message", "")
        msg = str(raw_msg or "")[:4000]
        stream_raw = str(entry.get("stream") or "stderr").lower()
        stream = "stderr" if stream_raw.startswith("err") else "stdout"
        ts = entry.get("ts") or datetime.now().astimezone().isoformat(
            timespec="milliseconds"
        )
        record = {
            "ts": ts,
            "level": level,
            "service": service_name,
            "pid": entry.get("pid"),
            "stream": stream,
            "msg": msg,
        }
        target = "err" if level in ("ERROR", "CRITICAL") else "out"
        path = safe_log_path(self._logs_dir, service_name, target)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(record, ensure_ascii=False, default=str)
            with _lock:
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        except OSError as exc:
            raise DomainError(f"не удалось записать лог: {exc}") from exc
        return {"ok": True, "service": service_name, "file": path.name, "level": level}
