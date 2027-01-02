"""Авто-инциденты по ошибкам в ``logs/<service>.err.log``.

EROR/CRITICAL-строки копятся в окне ``LOG_INCIDENT_WINDOW_SECONDS`` (по
умолчанию 60 с), затем объединяются в один pending-инцидент на сервис.
Перед созданием сравниваем время последней ошибки окна с ``created_at``
последнего инцидента сервиса: если ошибка старее уже сохранённого
инцидента — новый инцидент не создаётся.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from app_config import get_settings_store
from app_paths import LOGS_DIR
from app_validation import safe_log_path
from db.repositories import IncidentRepository, ServiceRepository
from db.session import SessionLocal
from observability import capture_exception

_LEVEL_RE = re.compile(r"\b(CRITICAL|ERROR)\b", re.IGNORECASE)
_LEVELS = {"ERROR", "CRITICAL"}
_MAX_SUMMARY_LINES = 15
_MAX_LINE_CHARS = 300


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _fmt_local(dt: Optional[datetime]) -> str:
    """Время в локальном поясе с явным смещением (для сообщений в лог)."""
    if dt is None:
        return "?"
    try:
        return _aware(dt).astimezone().isoformat(timespec="seconds")
    except Exception:  # noqa: BLE001
        return str(dt)


def _parse_ts(value) -> datetime:
    if isinstance(value, datetime):
        return _aware(value) or datetime.now(timezone.utc)
    if value:
        try:
            return _aware(datetime.fromisoformat(str(value).replace("Z", "+00:00"))) or datetime.now(timezone.utc)
        except (ValueError, TypeError):
            pass
    return datetime.now(timezone.utc)


def _parse_error_lines(data: str, service_name: str) -> List[dict]:
    """Разобрать JSONL-строки err.log и оставить только ERROR/CRITICAL."""
    records: List[dict] = []
    for raw in data.splitlines():
        line = raw.replace("\x00", "").strip()
        if not line:
            continue
        rec = None
        try:
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                rec = parsed
        except json.JSONDecodeError:
            rec = None
        if rec is None:
            # plain-text строка в err.log считаем ошибкой
            records.append(
                {
                    "ts": datetime.now(timezone.utc),
                    "level": "ERROR",
                    "msg": line,
                }
            )
            continue
        if str(rec.get("source") or "").lower() == "test_incident":
            # Синтетическая ошибка тестового инцидента: её уже сопровождает
            # созданный инцидент, авто-инцидент по ней не нужен.
            continue
        level = str(rec.get("level") or "").upper()
        msg = str(rec.get("msg") or rec.get("message") or "")
        if not msg:
            continue
        if level not in _LEVELS:
            continue
        records.append(
            {"ts": _parse_ts(rec.get("ts")), "level": level, "msg": msg}
        )
    return records


def _build_summary(service_name: str, records: List[dict], window: float) -> str:
    count = len(records)
    lines = []
    for rec in records[:_MAX_SUMMARY_LINES]:
        msg = rec["msg"].strip().replace("\n", " ")
        if len(msg) > _MAX_LINE_CHARS:
            msg = msg[:_MAX_LINE_CHARS] + "…"
        lines.append(f"- [{rec['level']}] {msg}")
    more = count - len(lines)
    text = (
        f"Сервис {service_name}: в err.log собрано ошибок: {count} "
        f"за окно {window:.0f} с.\n" + "\n".join(lines)
    )
    if more > 0:
        text += f"\n- ... ещё {more} строк"
    return text[:4000]


class LogIncidentWatcher:
    """Фоновый наблюдатель err.log: окно 60 с → один сводный инцидент."""

    def __init__(
        self,
        *,
        session_factory=SessionLocal,
        notifier=None,
        settings_store=None,
        logs_dir: Optional[Path] = None,
        poll_interval: float = 2.0,
    ) -> None:
        self._session_factory = session_factory
        self._notifier = notifier
        self._settings = settings_store if settings_store is not None else get_settings_store()
        self._logs_dir = Path(logs_dir) if logs_dir is not None else LOGS_DIR
        self._poll_interval = max(0.2, float(poll_interval))
        self._offsets: Dict[str, int] = {}
        self._buckets: Dict[str, dict] = {}
        self._task: Optional[asyncio.Task] = None

    async def _notify(self, incident_id: int, service_name: str, summary: str) -> None:
        if self._notifier is None:
            return
        try:
            await asyncio.to_thread(
                self._notifier.notify_incident_created,
                incident_id,
                service_name,
                summary,
            )
        except Exception:  # noqa: BLE001
            pass

    async def scan_once(self, now: Optional[float] = None) -> int:
        """Прочитать новые ошибки, закрыть созревшие окна, создать инциденты."""
        enabled = self._settings.get_bool("LOG_INCIDENT_ENABLED", True)
        window = max(1.0, self._settings.get_float("LOG_INCIDENT_WINDOW_SECONDS", 60))
        now_ts = time.time() if now is None else float(now)
        created = 0
        async with self._session_factory() as session:
            services = await ServiceRepository(session).list()
            by_name = {svc.name: svc for svc in services}
            active = set(by_name)
            # убираем состояние удалённых сервисов
            for name in list(self._offsets):
                if name not in active:
                    self._offsets.pop(name, None)
                    self._buckets.pop(name, None)
            for service in services:
                if not enabled:
                    # всё равно двигаем offset, чтобы старые строки не сработали позже
                    try:
                        path = safe_log_path(self._logs_dir, service.name, "err")
                    except ValueError:
                        continue
                    if path.exists():
                        try:
                            self._offsets[service.name] = path.stat().st_size
                        except OSError:
                            pass
                    continue
                try:
                    path = safe_log_path(self._logs_dir, service.name, "err")
                except ValueError:
                    continue
                if not path.exists():
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                offset = self._offsets.get(service.name, 0)
                if size < offset:
                    offset = 0  # файл пересоздан/очищен
                if size > offset:
                    try:
                        with path.open("rb") as fh:
                            fh.seek(offset)
                            data = fh.read()
                            self._offsets[service.name] = fh.tell()
                    except OSError:
                        continue
                    text = data.decode("utf-8", errors="replace")
                    records = _parse_error_lines(text, service.name)
                    if records:
                        bucket = self._buckets.setdefault(
                            service.name, {"started": now_ts, "records": []}
                        )
                        bucket["records"].extend(records)
            if not enabled:
                self._buckets.clear()
                return 0

            for name, bucket in list(self._buckets.items()):
                if now_ts - bucket["started"] < window:
                    continue
                records = bucket.get("records") or []
                self._buckets.pop(name, None)
                if not records:
                    continue
                service = by_name.get(name)
                if service is None:
                    continue
                latest = await IncidentRepository(session).latest_for_service(service.id)
                latest_at = _aware(latest.created_at) if latest is not None else None
                candidate_at = _aware(max(r["ts"] for r in records))
                if latest_at is not None and candidate_at is not None and candidate_at <= latest_at:
                    print(
                        f"[log_watcher] {name}: ошибки старее последнего инцидента "
                        f"#{latest.id} (инцидент: {_fmt_local(latest_at)}; "
                        f"последняя ошибка: {_fmt_local(candidate_at)}) — пропускаю"
                    )
                    continue
                summary = _build_summary(name, records, window)
                incident = await IncidentRepository(session).create(
                    service.id, summary, status="pending"
                )
                created += 1
                print(
                    f"[log_watcher] {name}: создан инцидент #{incident.id} "
                    f"по {len(records)} строкам err.log"
                )
                await self._notify(incident.id, name, summary)
        return created

    async def _run(self) -> None:
        while True:
            try:
                await self.scan_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                capture_exception(exc)
                print(f"[log_watcher] ошибка сканирования err.log: {exc}")
            await asyncio.sleep(self._poll_interval)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
