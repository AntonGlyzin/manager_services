"""Тесты внешних сервисов (health-check), авто-инцидентов, Telegram и расширений."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

import ai.tools.registry as tool_registry
import plugins as plugins_pkg
from application.health_monitor import ServiceHealthMonitor
from application.notifications import TelegramNotifier
from application.process_service import ProcessService
from application.service_catalog import ServiceCatalog
from application.status_reconciler import StatusReconciler
from db.models import Incident
from db.repositories import ServiceRepository
from db.session import SessionLocal, init_db
from domain.errors import ValidationError
from settings.schema import DEFAULTS
from settings.store import SettingsStore
from tests.test_service_catalog import FakeProcessManager


def _unique(prefix: str = "mon") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


class FakeNotifier:
    def __init__(self) -> None:
        self.statuses: list[tuple] = []
        self.incidents: list[tuple] = []
        self.finished: list[tuple] = []

    def notify_service_status(self, service_name, old, new):
        self.statuses.append((service_name, old, new))
        return True

    def notify_incident_created(self, incident_id, service_name, summary):
        self.incidents.append((incident_id, service_name, summary))
        return True

    def notify_incident_finished(self, incident_id, service_name, ok, error=None):
        self.finished.append((incident_id, service_name, ok, error))
        return True


class FakeStatusManager(FakeProcessManager):
    def __init__(self) -> None:
        super().__init__()
        self.service_status_values: dict[str, str] = {}

    def service_statuses(self):
        return dict(self.service_status_values)


def _store(tmp_path, **values) -> SettingsStore:
    env = dict(values)
    return SettingsStore(lambda: tmp_path / ".env", defaults=DEFAULTS, environ=env)


async def test_external_service_mode_health_url_and_process_action(tmp_path):
    await init_db()
    pm = FakeProcessManager()
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        name = _unique("ext")
        with pytest.raises(ValidationError, match="health_url"):
            await catalog.create(name=name, mode="external")
        with pytest.raises(ValidationError, match="http"):
            await catalog.create(name=name, mode="external", health_url="ftp://x")
        with pytest.raises(ValidationError, match="режим"):
            await catalog.create(name=name, mode="weird")

        svc = await catalog.create(
            name=name, mode="external", health_url=" http://127.0.0.1:8101/health "
        )
        assert svc.mode == "external"
        assert svc.health_url == "http://127.0.0.1:8101/health"
        # внешний сервис не регистрируется как managed-процесс
        assert not any(call[0] == "register_service" and call[1] == name for call in pm.calls)
        service = ProcessService(session, pm, logs_dir=tmp_path)
        with pytest.raises(ValidationError, match="не управляется"):
            await service.perform_action(name, "start")

        # переключение external → managed регистрирует процесс
        updated = await catalog.update(svc.id, mode="managed", source_path="")
        assert updated.mode == "managed"
        assert any(call[0] == "register_service" and call[1] == name for call in pm.calls)
        # обратно в external — процесс снимается
        await catalog.update(svc.id, mode="external", health_url="http://127.0.0.1:8101/health")
        assert ("unregister_service", name) in pm.calls
        await catalog.delete(svc.id)


async def test_health_monitor_marks_offline_creates_incident_and_recovers(tmp_path):
    await init_db()
    pm = FakeProcessManager()
    notifier = FakeNotifier()
    store = _store(
        tmp_path,
        SERVICE_HEALTH_FAILURES="2",
        SERVICE_HEALTH_TIMEOUT="1",
        AUTO_INCIDENT_ENABLED="1",
        AUTO_INCIDENT_COOLDOWN="300",
    )
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(
            name=_unique("health"), mode="external", health_url="http://127.0.0.1:9/health"
        )
        probes = [False, False, False, True]
        monitor = ServiceHealthMonitor(
            notifier=notifier,
            settings_store=store,
            probe_fn=lambda url, timeout: probes.pop(0),
        )
        try:
            assert await monitor.check_once() == 1
            await session.refresh(svc)
            assert svc.status == "unknown"  # порог ещё не достигнут
            assert notifier.incidents == []

            assert await monitor.check_once() == 1
            await session.refresh(svc)
            assert svc.status == "offline"
            assert len(notifier.incidents) == 1
            incident_id, service_name, summary = notifier.incidents[0]
            assert service_name == svc.name and svc.name in summary
            count = await session.scalar(
                select(func.count()).select_from(Incident).where(Incident.service_id == svc.id)
            )
            assert count == 1

            # всё ещё недоступен — повторного инцидента нет
            await monitor.check_once()
            assert len(notifier.incidents) == 1

            # восстановился
            await monitor.check_once()
            await session.refresh(svc)
            assert svc.status == "online"
            assert any(s[2] == "online" for s in notifier.statuses)
        finally:
            await catalog.delete(svc.id)


async def test_push_mode_heartbeat_and_ttl(tmp_path):
    from datetime import datetime, timedelta, timezone

    from application.heartbeat_service import HeartbeatService

    await init_db()
    pm = FakeProcessManager()
    notifier = FakeNotifier()
    store = _store(
        tmp_path,
        SERVICE_HEARTBEAT_TTL="1",
        AUTO_INCIDENT_ENABLED="1",
        AUTO_INCIDENT_COOLDOWN="300",
    )
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(name=_unique("push"), mode="push")
        assert svc.mode == "push" and not svc.health_url
        assert not any(c[0] == "register_service" and c[1] == svc.name for c in pm.calls)
        with pytest.raises(ValidationError):
            await catalog.create(name=_unique("push2"), mode="push", health_url="http://x/health")

        hb = HeartbeatService(session, notifier=notifier)
        result = await hb.record(svc.name, {"cpu": 12, "queue": 3})
        assert result["ok"] is True and result["status"] == "online"
        await session.refresh(svc)
        assert svc.status == "online" and svc.last_heartbeat_at is not None
        assert "cpu" in (svc.heartbeat_payload or "")

        # искусственно состарим heartbeat -> монитор переведёт в offline и создаст инцидент
        svc.last_heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        await session.commit()
        monitor = ServiceHealthMonitor(
            notifier=notifier, settings_store=store, probe_fn=lambda url, timeout: True
        )
        try:
            assert await monitor.check_once() >= 1
            await session.refresh(svc)
            assert svc.status == "offline"
            assert len(notifier.incidents) == 1
            assert "heartbeat" in notifier.incidents[0][2]

            # свежий heartbeat возвращает online
            await hb.record(svc.name, {"cpu": 1})
            await session.refresh(svc)
            assert svc.status == "online"
            assert any(s[2] == "online" for s in notifier.statuses)
        finally:
            await catalog.delete(svc.id)


async def test_retry_failed_incident_and_latest_report():
    from application.incident_service import IncidentService
    from db.models import AiAnalysis, Incident

    await init_db()
    pm = FakeProcessManager()
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(name=_unique("retry"))
        incidents = IncidentService(session)
        incident, _ = await incidents.create(svc.name, "retry me")
        try:
            # pending перезапускать нельзя
            with pytest.raises(Exception):
                await incidents.retry(incident.id)
            incident.status = "failed"
            session.add(
                AiAnalysis(
                    incident_id=incident.id,
                    ai_status="failed",
                    error="LLM unavailable",
                    tokens_used=0,
                    steps=0,
                )
            )
            await session.commit()
            retried = await incidents.retry(incident.id)
            assert retried.status == "pending" and retried.attempts == 0
            assert retried.last_error is None
            count = await session.scalar(
                select(func.count()).select_from(AiAnalysis).where(
                    AiAnalysis.incident_id == incident.id
                )
            )
            assert count == 0
        finally:
            await catalog.delete(svc.id)


async def test_status_reconciler_auto_incident_with_cooldown(tmp_path):
    await init_db()
    pm = FakeStatusManager()
    notifier = FakeNotifier()
    store = _store(
        tmp_path, AUTO_INCIDENT_ENABLED="1", AUTO_INCIDENT_COOLDOWN="300"
    )
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(name=_unique("crash"), source_path="")
        repo = ServiceRepository(session)
        await repo.sync_statuses({svc.name: "online"})
        reconciler = StatusReconciler(
            pm, session_factory=SessionLocal, notifier=notifier, settings_store=store
        )
        try:
            pm.service_status_values = {svc.name: "errored"}
            changed = await reconciler.reconcile_once()
            assert changed >= 1
            await session.refresh(svc)
            assert svc.status == "errored"
            assert len(notifier.incidents) == 1
            assert notifier.incidents[0][1] == svc.name
            assert any(s[2] == "errored" for s in notifier.statuses)
            count = await session.scalar(
                select(func.count()).select_from(Incident).where(Incident.service_id == svc.id)
            )
            assert count == 1

            # повторный проход не дублирует инцидент
            await reconciler.reconcile_once()
            assert len(notifier.incidents) == 1

            # восстановление -> online + уведомление
            pm.service_status_values = {svc.name: "online"}
            await reconciler.reconcile_once()
            await session.refresh(svc)
            assert svc.status == "online"
            assert any(s[2] == "online" for s in notifier.statuses)

            # повторное падение в пределах cooldown — инцидент не создаётся
            pm.service_status_values = {svc.name: "errored"}
            await reconciler.reconcile_once()
            await session.refresh(svc)
            assert svc.status == "errored"
            assert len(notifier.incidents) == 1
        finally:
            await catalog.delete(svc.id)


def test_telegram_notifier_with_fake_sender():
    sent: list[tuple] = []

    def sender(token, chat_id, text):
        sent.append((token, chat_id, text))
        return True, "ok"

    disabled = TelegramNotifier(
        SettingsStore(lambda: __import__("pathlib").Path("x.env"), defaults={}, environ={}),
        sender=sender,
    )
    assert disabled.enabled is False
    assert disabled.send("hello") is False and sent == []
    assert disabled.send_test()["ok"] is False

    env = {
        "TELEGRAM_ENABLED": "1",
        "TELEGRAM_BOT_TOKEN": "123:abc",
        "TELEGRAM_CHAT_ID": "777",
    }
    notifier = TelegramNotifier(
        SettingsStore(lambda: __import__("pathlib").Path("x.env"), defaults={}, environ=env),
        sender=sender,
    )
    assert notifier.enabled is True
    assert notifier.send("hello") is True
    assert sent[-1] == ("123:abc", "777", "hello")
    assert notifier.notify_incident_created(5, "sAuth", "boom") is True
    assert "Инцидент #5" in sent[-1][2] and "sAuth" in sent[-1][2]
    assert notifier.notify_service_status("sAuth", "online", "errored") is True
    assert "sAuth" in sent[-1][2] and "errored" in sent[-1][2]
    result = notifier.send_test()
    assert result["ok"] is True and "Тестовое" not in result["detail"]


def test_external_tool_and_plugin_discovery(tmp_path, monkeypatch):
    tool_dir = tmp_path / "ai_tools"
    tool_dir.mkdir()
    (tool_dir / "my_tool.py").write_text(
        "from ai.tools.base import AgentTool, _dumps\n"
        "class MyTool(AgentTool):\n"
        "    name = 'my_custom_tool'\n"
        "    description = 'custom'\n"
        "    async def run(self, **kwargs):\n"
        "        return _dumps({'ok': True})\n",
        encoding="utf-8",
    )
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    (plugin_dir / "my_plugin.py").write_text(
        "from plugins.base import Plugin\n"
        "class MyPlugin(Plugin):\n"
        "    name = 'my_custom_plugin'\n"
        "    title = 'My'\n"
        "    def run(self, ctx, params, progress):\n"
        "        return {'ok': True}\n",
        encoding="utf-8",
    )
    original_tool_dir = tool_registry.AI_TOOLS_DIR
    original_plugin_dir = plugins_pkg.PLUGINS_DIR
    try:
        monkeypatch.setattr(tool_registry, "AI_TOOLS_DIR", tool_dir)
        monkeypatch.setattr(plugins_pkg, "PLUGINS_DIR", plugin_dir)
        tool_registry.discover_tools(force=True)
        plugins_pkg.discover_plugins(force=True)
        names = {cls.name for cls in tool_registry.tool_classes()}
        assert "my_custom_tool" in names and "get_service_status" in names
        assert plugins_pkg.get_plugin_class("my_custom_plugin") is not None
        assert plugins_pkg.get_plugin_class("rag_index") is not None
    finally:
        monkeypatch.setattr(tool_registry, "AI_TOOLS_DIR", original_tool_dir)
        monkeypatch.setattr(plugins_pkg, "PLUGINS_DIR", original_plugin_dir)
        tool_registry.discover_tools(force=True)
        plugins_pkg.discover_plugins(force=True)
