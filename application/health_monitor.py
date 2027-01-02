"""Периодическая проверка внешних сервисов по health_url (HTTP GET).

Внешний сервис (например, отдельный exe) не управляется процессным
менеджером: менеджер опрашивает его health URL, после N неудач переводит
``Service.status`` в ``offline``, создаёт pending-инцидент и уведомляет
Telegram; при восстановлении — ``online`` и уведомление up.
"""

from __future__ import annotations

import asyncio
import time
import urllib.error
import urllib.request
from contextlib import suppress
from datetime import datetime, timezone
from typing import Callable, Dict, Optional, Tuple

from app_config import get_settings_store
from db.repositories import IncidentRepository, ServiceRepository
from db.session import SessionLocal
from observability import capture_exception

ProbeFn = Callable[[str, float], bool]


def http_probe(url: str, timeout: float) -> bool:
    """GET health URL: успех — HTTP 2xx/3xx."""
    try:
        request = urllib.request.Request(
            url, headers={"Accept": "application/json, text/plain, */*"}
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return 200 <= int(getattr(response, "status", response.getcode())) < 400
    except (urllib.error.URLError, OSError, ValueError):
        return False
    except Exception:  # noqa: BLE001 — недоступность сервиса штатная ситуация
        return False


class ServiceHealthMonitor:
    """Фоновый health-check внешних сервисов + авто-инциденты и Telegram."""

    def __init__(
        self,
        *,
        session_factory=SessionLocal,
        notifier=None,
        settings_store=None,
        probe_fn: Optional[ProbeFn] = None,
    ) -> None:
        self._session_factory = session_factory
        self._notifier = notifier
        self._settings = settings_store if settings_store is not None else get_settings_store()
        self._probe = probe_fn or http_probe
        self._failures: Dict[str, int] = {}
        self._down: set[str] = set()
        self._last_incident: Dict[str, float] = {}
        self._task: Optional[asyncio.Task] = None

    async def _notify_status(self, name: str, old: str, new: str) -> None:
        if self._notifier is None:
            return
        try:
            await asyncio.to_thread(self._notifier.notify_service_status, name, old, new)
        except Exception as exc:  # noqa: BLE001
            capture_exception(exc)

    async def _notify_incident(self, incident: dict) -> None:
        if self._notifier is None:
            return
        try:
            await asyncio.to_thread(
                self._notifier.notify_incident_created,
                incident["id"],
                incident["service"],
                incident["summary"],
            )
        except Exception as exc:  # noqa: BLE001
            capture_exception(exc)

    async def check_once(self) -> int:
        """Проверить health_url всех внешних сервисов; вернуть число проверенных."""
        store = self._settings
        auto_enabled = store.get_bool("AUTO_INCIDENT_ENABLED", True)
        cooldown = max(0.0, store.get_float("AUTO_INCIDENT_COOLDOWN", 300))
        timeout = max(0.1, store.get_float("SERVICE_HEALTH_TIMEOUT", 3))
        threshold = max(1, store.get_int("SERVICE_HEALTH_FAILURES", 3))
        checked = 0
        async with self._session_factory() as session:
            repo = ServiceRepository(session)
            all_services = await repo.list()
            services = [
                svc
                for svc in all_services
                if (svc.mode or "managed") == "external" and (svc.health_url or "").strip()
            ]
            for svc in services:
                checked += 1
                name = svc.name
                url = (svc.health_url or "").strip()
                ok = await asyncio.to_thread(self._probe, url, timeout)
                if ok:
                    self._failures[name] = 0
                    was_down = name in self._down
                    self._down.discard(name)
                    if svc.status != "online":
                        await repo.sync_statuses({name: "online"})
                    if was_down:
                        await self._notify_status(name, "offline", "online")
                    continue
                self._failures[name] = self._failures.get(name, 0) + 1
                if self._failures[name] < threshold or name in self._down:
                    continue
                old_status = svc.status or "unknown"
                self._down.add(name)
                await repo.sync_statuses({name: "offline"})
                await self._notify_status(name, old_status, "offline")
                if not auto_enabled:
                    continue
                now = time.monotonic()
                last = self._last_incident.get(name)
                if last is not None and now - last < cooldown:
                    continue
                summary = (
                    f"Сервис {name} недоступен: health-check {url} не отвечает "
                    f"({self._failures[name]} проверок подряд)."
                )
                incident = await IncidentRepository(session).create(
                    svc.id, summary, status="pending"
                )
                self._last_incident[name] = now
                await self._notify_incident(
                    {"id": incident.id, "service": name, "summary": summary}
                )

            # push-сервисы: проверяем свежесть последнего heartbeat
            ttl = max(1.0, store.get_float("SERVICE_HEARTBEAT_TTL", 60))
            control_grace = max(
                0.0, store.get_float("SERVICE_CONTROL_GRACE", 120)
            )
            now_dt = datetime.now(timezone.utc)
            for svc in all_services:
                if (svc.mode or "managed") != "push":
                    continue
                checked += 1
                name = svc.name
                if (svc.status or "").strip().lower() == "stopped":
                    # сервис остановлен вручную из консоли: это не offline
                    self._failures[name] = 0
                    self._down.discard(name)
                    continue
                if control_grace > 0 and svc.last_control_at is not None:
                    acted = svc.last_control_at
                    if acted.tzinfo is None:
                        acted = acted.replace(tzinfo=timezone.utc)
                    if (now_dt - acted).total_seconds() < control_grace:
                        # окно тишины после ручного start/restart: даём сервису
                        # подняться и прислать первый heartbeat
                        continue
                hb = svc.last_heartbeat_at
                if hb is None:
                    continue  # ждём первый heartbeat
                if hb.tzinfo is None:
                    hb = hb.replace(tzinfo=timezone.utc)
                age = (now_dt - hb).total_seconds()
                if age <= ttl:
                    self._failures[name] = 0
                    self._down.discard(name)
                    if svc.status != "online":
                        old_status = svc.status or "unknown"
                        await repo.sync_statuses({name: "online"})
                        if old_status in ("offline", "errored"):
                            await self._notify_status(name, old_status, "online")
                    continue
                if name in self._down:
                    continue
                old_status = svc.status or "unknown"
                self._down.add(name)
                await repo.sync_statuses({name: "offline"})
                await self._notify_status(name, old_status, "offline")
                if not auto_enabled:
                    continue
                now = time.monotonic()
                last = self._last_incident.get(name)
                if last is not None and now - last < cooldown:
                    continue
                summary = (
                    f"Сервис {name} не присылает heartbeat дольше {ttl:.0f} с "
                    f"(последний: {hb.isoformat()})."
                )
                incident = await IncidentRepository(session).create(
                    svc.id, summary, status="pending"
                )
                self._last_incident[name] = now
                await self._notify_incident(
                    {"id": incident.id, "service": name, "summary": summary}
                )
        return checked

    async def _run(self) -> None:
        while True:
            interval = max(1.0, self._settings.get_float("SERVICE_HEALTH_INTERVAL", 15))
            await asyncio.sleep(interval)
            try:
                await self.check_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                capture_exception(exc)
                print(f"[web] health-check сервисов: {exc}")

    def start(self) -> None:
        """Запустить фоновую задачу (идемпотентно)."""
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Остановить фоновую задачу."""
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
