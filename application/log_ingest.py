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

from .diagnostics import diagnostics_broker

_LEVEL_RANK = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}
_lock = threading.Lock()
_nul_checked: set[str] = set()


def _repair_nul_log(path: Path) -> None:
    """Убрать NUL-байты из начала файла после гонки truncate/записи.

    На Windows при одновременном truncate и записи из другого процесса в
    начале файла могут остаться нулевые байты (файл становится «дырявым»).
    Такие строки ломают JSONL-парсеры; чиним один раз на путь за процесс.
    """
    key = str(path)
    if key in _nul_checked:
        return
    _nul_checked.add(key)
    try:
        if not path.exists():
            return
        with path.open("rb") as fh:
            head = fh.read(4096)
        if b"\x00" not in head:
            return
        data = path.read_bytes().replace(b"\x00", b"")
        tmp = path.with_suffix(path.suffix + ".repair.tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    except OSError:
        pass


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
                _repair_nul_log(path)
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        except OSError as exc:
            raise DomainError(f"не удалось записать лог: {exc}") from exc
        result: Dict[str, Any] = {
            "ok": True,
            "service": service_name,
            "file": path.name,
            "level": level,
        }
        # При ошибке сразу просим клиент прислать снимок последних логов
        # (включая INFO/WARNING, которые не пересылались по фильтру).
        if level in ("ERROR", "CRITICAL"):
            try:
                result["diagnostics"] = diagnostics_broker.request(service_name)
            except Exception:  # noqa: BLE001
                pass
        return result

    def save_snapshot(self, service_name: str, entries: Any) -> dict:
        """Сохранить присланный клиентом снимок последних логов (JSONL)."""
        if not is_valid_service_name(service_name):
            raise ValidationError("некорректное имя сервиса")
        if not isinstance(entries, list):
            raise ValidationError("logs должен быть списком")
        if len(entries) > 1000:
            entries = entries[-1000:]
        now_iso = datetime.now().astimezone().isoformat(timespec="milliseconds")
        records = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            msg = str(
                (entry.get("msg") if "msg" in entry else entry.get("message", ""))
                or ""
            )[:4000]
            if not msg:
                continue
            level = _normalize_level(entry.get("level"))
            stream_raw = str(entry.get("stream") or "stderr").lower()
            stream = "stderr" if stream_raw.startswith("err") else "stdout"
            records.append(
                {
                    "ts": str(entry.get("ts") or now_iso),
                    "level": level,
                    "service": service_name,
                    "pid": entry.get("pid"),
                    "stream": stream,
                    "source": "snapshot",
                    "msg": msg,
                }
            )
        path = safe_log_path(self._logs_dir, service_name, "snapshot")
        tmp = path.with_suffix(path.suffix + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = "".join(
                json.dumps(rec, ensure_ascii=False, default=str) + "\n"
                for rec in records
            )
            with _lock:
                tmp.write_text(payload, encoding="utf-8")
                tmp.replace(path)
        except OSError as exc:
            raise DomainError(f"не удалось записать снимок логов: {exc}") from exc
        return {
            "ok": True,
            "service": service_name,
            "file": path.name,
            "count": len(records),
        }
