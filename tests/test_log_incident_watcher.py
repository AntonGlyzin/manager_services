"""Тесты авто-инцидентов по err.log: окно 60 с, объединение, фильтр по времени."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select

from application.log_incident_watcher import LogIncidentWatcher
from application.service_catalog import ServiceCatalog
from db.models import Incident
from db.session import SessionLocal, init_db
from settings.schema import DEFAULTS
from settings.store import SettingsStore
from tests.test_service_catalog import FakeProcessManager
from tests.test_monitoring_and_telegram import FakeNotifier, _store


def _unique(prefix: str = "logw") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def test_parse_error_lines_converts_local_offset_to_utc():
    from application.log_incident_watcher import _parse_error_lines

    records = _parse_error_lines(
        json.dumps(
            {
                "ts": "2027-01-01T14:00:01.500+03:00",
                "level": "ERROR",
                "msg": "local offset error",
            }
        )
        + "\n",
        "svc_local",
    )
    assert len(records) == 1
    assert records[0]["ts"] == datetime(2027, 1, 1, 11, 0, 1, 500000, tzinfo=timezone.utc)


def _append(path: Path, records: list[dict]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


async def test_log_watcher_batches_window_and_skips_stale(tmp_path):
    await init_db()
    pm = FakeProcessManager()
    notifier = FakeNotifier()
    store = _store(
        tmp_path,
        LOG_INCIDENT_ENABLED="1",
        LOG_INCIDENT_WINDOW_SECONDS="1",
    )
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    name = _unique("logw")
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(name=name)
        try:
            watcher = LogIncidentWatcher(
                session_factory=SessionLocal,
                notifier=notifier,
                settings_store=store,
                logs_dir=logs_dir,
                poll_interval=0.2,
            )
            err_log = logs_dir / f"{name}.err.log"
            now = datetime.now(timezone.utc)
            _append(
                err_log,
                [
                    {"ts": _ts(now), "level": "ERROR", "msg": "first boom"},
                    {"ts": _ts(now), "level": "WARNING", "msg": "just warning"},
                    {"ts": _ts(now), "level": "CRITICAL", "msg": "second boom"},
                ],
            )
            # окно ещё не прошло — инцидент не создан
            assert await watcher.scan_once(now=1000.0) == 0
            # окно 1 с прошло — один сводный инцидент по ERROR+CRITICAL
            assert await watcher.scan_once(now=1001.5) == 1
            count = await session.scalar(
                select(func.count()).select_from(Incident).where(Incident.service_id == svc.id)
            )
            assert count == 1
            incident = await session.scalar(
                select(Incident).where(Incident.service_id == svc.id).order_by(Incident.id.desc())
            )
            assert incident.status == "pending"
            assert "second boom" in incident.summary and "first boom" in incident.summary
            assert "just warning" not in incident.summary
            assert "собрано ошибок: 2" in incident.summary
            assert len(notifier.incidents) == 1

            created_at = incident.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)

            # ошибка старее сохранённого инцидента — новый инцидент не нужен
            _append(
                err_log,
                [
                    {
                        "ts": _ts(created_at - timedelta(seconds=30)),
                        "level": "ERROR",
                        "msg": "stale old error",
                    }
                ],
            )
            assert await watcher.scan_once(now=1002.0) == 0
            assert await watcher.scan_once(now=1003.5) == 0
            count = await session.scalar(
                select(func.count()).select_from(Incident).where(Incident.service_id == svc.id)
            )
            assert count == 1

            # ошибка новее сохранённого инцидента — создаётся новый
            _append(
                err_log,
                [
                    {
                        "ts": _ts(created_at + timedelta(seconds=30)),
                        "level": "ERROR",
                        "msg": "fresh new error",
                    }
                ],
            )
            assert await watcher.scan_once(now=1004.0) == 0
            assert await watcher.scan_once(now=1005.5) == 1
            count = await session.scalar(
                select(func.count()).select_from(Incident).where(Incident.service_id == svc.id)
            )
            assert count == 2
        finally:
            await catalog.delete(svc.id)


async def test_log_watcher_disabled_does_not_create(tmp_path):
    await init_db()
    pm = FakeProcessManager()
    store = _store(
        tmp_path,
        LOG_INCIDENT_ENABLED="0",
        LOG_INCIDENT_WINDOW_SECONDS="1",
    )
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    name = _unique("logw")
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(name=name)
        try:
            watcher = LogIncidentWatcher(
                session_factory=SessionLocal,
                settings_store=store,
                logs_dir=logs_dir,
            )
            _append(
                logs_dir / f"{name}.err.log",
                [{"ts": _ts(datetime.now(timezone.utc)), "level": "ERROR", "msg": "boom"}],
            )
            assert await watcher.scan_once(now=1000.0) == 0
            assert await watcher.scan_once(now=1002.0) == 0
            count = await session.scalar(
                select(func.count()).select_from(Incident).where(Incident.service_id == svc.id)
            )
            assert count == 0
        finally:
            await catalog.delete(svc.id)
