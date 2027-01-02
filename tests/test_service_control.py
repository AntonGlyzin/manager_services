"""Тесты управления push-сервисами по имени службы/процесса (без PID)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from application.health_monitor import ServiceHealthMonitor
from application.process_service import ProcessService
from application.service_catalog import ServiceCatalog
from db.models import RestartHistory
from db.repositories import ServiceRepository
from db.session import SessionLocal, init_db
from domain.errors import ValidationError
from runtime.service_control import (
    ServiceController,
    normalize_control_type,
    validate_control_target,
)
from settings.schema import DEFAULTS
from settings.store import SettingsStore
from tests.conftest import unique_name
from tests.test_service_catalog import FakeProcessManager


class FakeRunner:
    """Фейковый запуск внешних команд: отдаёт заранее заданные ответы по очереди."""

    def __init__(self, responses=None, by_command=None):
        self.responses = list(responses or [])
        self.by_command = dict(by_command or {})
        self.calls: list[tuple[list[str], float]] = []

    def __call__(self, command, timeout=10.0):
        self.calls.append((list(command), timeout))
        key = tuple(command)
        if key in self.by_command:
            value = self.by_command[key]
            if callable(value):
                value = value(command)
            return value
        if self.responses:
            return self.responses.pop(0)
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _proc(stdout: str = "", stderr: str = "", returncode: int = 0):
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class FakePm2:
    def __init__(self, names=("svc_pm2",)):
        self.names = set(names)
        self.available_flag = True
        self.calls: list[tuple[list[str], str]] = []

    def available(self):
        return self.available_flag

    def by_name(self):
        return {name: {"name": name} for name in self.names}

    def action(self, args, name):
        self.calls.append((list(args), name))
        return {
            "name": name,
            "source": "pm2",
            "status": "online",
            "ok": True,
            "method": "pm2",
            "detail": "done",
        }


class FakeController:
    """Фейковый контроллер для ProcessService."""

    def __init__(self, result=None):
        self.calls: list[tuple] = []
        self.result = result or {
            "ok": True,
            "status": "online",
            "method": "windows_service",
            "error": "",
            "detail": "",
        }

    def action(self, service_name, control_type, control_target, action):
        self.calls.append((service_name, control_type, control_target, action))
        result = dict(self.result)
        if action == "stop" and result.get("ok"):
            result["status"] = "stopped"
        return result


def test_control_target_validation_and_helpers():
    assert normalize_control_type(None) == "none"
    assert normalize_control_type(" WINDOWS_SERVICE ") == "windows_service"
    assert validate_control_target(" sAuthSvc ") == "sAuthSvc"
    assert validate_control_target("sAuth.service") == "sAuth.service"
    for bad in ("", "   ", "-f", "bad\nname", "x" * 201):
        with pytest.raises(ValueError):
            validate_control_target(bad)


def test_service_catalog_control_validation_and_updates():
    import asyncio

    async def scenario():
        await init_db()
        pm = FakeProcessManager()
        async with SessionLocal() as session:
            catalog = ServiceCatalog(session, pm)
            name = unique_name("ctrl")
            with pytest.raises(ValidationError, match="тип управления"):
                await catalog.create(name=name, mode="push", control_type="weird")
            with pytest.raises(ValidationError, match="control_target"):
                await catalog.create(
                    name=name, mode="push", control_type="windows_service"
                )
            with pytest.raises(ValidationError, match="control_target"):
                await catalog.create(
                    name=name,
                    mode="push",
                    control_type="windows_service",
                    control_target="-bad",
                )
            with pytest.raises(ValidationError, match="только для push"):
                await catalog.create(
                    name=name,
                    mode="managed",
                    control_type="windows_service",
                    control_target="sAuthSvc",
                )
            with pytest.raises(ValidationError, match="без control_type"):
                await catalog.create(
                    name=name, mode="push", control_target="sAuthSvc"
                )

            svc = await catalog.create(
                name=name,
                mode="push",
                control_type="windows_service",
                control_target=" sAuthSvc ",
            )
            assert svc.control_type == "windows_service"
            assert svc.control_target == "sAuthSvc"

            # смена только цели сохраняет тип
            updated = await catalog.update(svc.id, control_target="sAuthSvc2")
            assert updated.control_type == "windows_service"
            assert updated.control_target == "sAuthSvc2"

            # явный none очищает цель
            cleared = await catalog.update(svc.id, control_type="none")
            assert cleared.control_type == "none" and cleared.control_target == ""

            # включаем снова и меняем режим — управление сбрасывается
            await catalog.update(
                svc.id, control_type="pm2", control_target="sAuth"
            )
            moved = await catalog.update(svc.id, mode="external", health_url="http://127.0.0.1:9/health")
            assert moved.control_type == "none" and moved.control_target == ""
            with pytest.raises(ValidationError, match="только для push"):
                await catalog.update(
                    svc.id, control_type="pm2", control_target="sAuth"
                )
            await catalog.delete(svc.id)

    asyncio.run(scenario())


def test_windows_service_controller_start_stop_restart_and_errors():
    sc_path = r"C:\Windows\System32\sc.exe"
    runner = FakeRunner(
        by_command={
            (sc_path, "stop", "sAuthSvc"): _proc("SERVICE_NAME: sAuthSvc\n"),
            (sc_path, "query", "sAuthSvc"): _proc(
                "SERVICE_NAME: sAuthSvc\n        STATE              : 1  STOPPED\n"
            ),
            (sc_path, "start", "sAuthSvc"): _proc("SERVICE_NAME: sAuthSvc\n"),
        }
    )
    # после start query вернёт RUNNING
    query_calls = {"n": 0}

    def query_response(command):
        query_calls["n"] += 1
        if query_calls["n"] == 1:
            return _proc(
                "        STATE              : 1  STOPPED\n"
            )
        return _proc("        STATE              : 4  RUNNING\n")

    runner.by_command[(sc_path, "query", "sAuthSvc")] = query_response
    controller = ServiceController(
        runner=runner,
        which=lambda name: sc_path if name in ("sc", "sc.exe") else None,
        sleep=lambda _: None,
        platform_name="nt",
    )
    assert controller.availability("windows_service") == (True, "")

    result = controller.action("sAuth", "windows_service", "sAuthSvc", "restart")
    assert result["ok"] is True and result["status"] == "online"
    assert result["method"] == "windows_service"
    commands = [cmd for cmd, _ in runner.calls]
    assert commands[0] == [sc_path, "stop", "sAuthSvc"]
    assert [sc_path, "start", "sAuthSvc"] in commands
    assert commands.count([sc_path, "query", "sAuthSvc"]) == 2

    # уже остановлена / уже запущена — не ошибка
    already_stopped = ServiceController(
        runner=FakeRunner([_proc("", "not started", 1062)]),
        which=lambda name: sc_path if name in ("sc", "sc.exe") else None,
        platform_name="nt",
    ).action("sAuth", "windows_service", "sAuthSvc", "stop")
    assert already_stopped["ok"] is True and already_stopped["status"] == "stopped"

    already_running = ServiceController(
        runner=FakeRunner([_proc("", "already running", 1056)]),
        which=lambda name: sc_path if name in ("sc", "sc.exe") else None,
        platform_name="nt",
    ).action("sAuth", "windows_service", "sAuthSvc", "start")
    assert already_running["ok"] is True and already_running["status"] == "online"

    failed = ServiceController(
        runner=FakeRunner([_proc("", "service not found", 1060)]),
        which=lambda name: sc_path if name in ("sc", "sc.exe") else None,
        platform_name="nt",
    ).action("sAuth", "windows_service", "sAuthSvc", "start")
    assert failed["ok"] is False and failed["status"] == "errored"
    assert "service not found" in failed["error"]

    # локализованный sc query: числовое состояние всё равно распознаётся
    assert ServiceController._parse_sc_state("  СОСТОЯНИЕ : 4  RUNNING") == 4
    assert ServiceController._parse_sc_state("  STATE : 1 STOPPED") == 1
    assert ServiceController._parse_sc_state("  TYPE : 10 WIN32_OWN_PROCESS") is None


def test_systemd_controller_action_and_availability():
    runner = FakeRunner([_proc("", "", 0)])
    controller = ServiceController(
        runner=runner,
        which=lambda name: "/bin/systemctl" if name == "systemctl" else None,
        platform_name="posix",
    )
    assert controller.availability("systemd") == (True, "")
    result = controller.action("sAuth", "systemd", "sAuth.service", "restart")
    assert result["ok"] is True and result["status"] == "online"
    assert [cmd for cmd, _ in runner.calls] == [
        ["systemctl", "restart", "sAuth.service"]
    ]

    failed = ServiceController(
        runner=FakeRunner([_proc("", "Unit sAuth.service not found.", 5)]),
        which=lambda name: "/bin/systemctl" if name == "systemctl" else None,
        platform_name="posix",
    ).action("sAuth", "systemd", "sAuth.service", "start")
    assert failed["ok"] is False and "not found" in failed["error"]

    # на Windows systemd недоступен
    win = ServiceController(platform_name="nt")
    ok, reason = win.availability("systemd")
    assert ok is False and "Linux" in reason


def test_pm2_controller_uses_existing_backend():
    pm2 = FakePm2(["sAuth"])
    controller = ServiceController(
        pm2_backend=pm2,
        runner=FakeRunner(),
        which=lambda name: None,
        platform_name="posix",
    )
    assert controller.availability("pm2") == (True, "")

    stop_res = controller.action("sAuth", "pm2", "sAuth", "stop")
    assert stop_res["ok"] is True and stop_res["status"] == "stopped"
    assert pm2.calls[-1] == (["stop", "sAuth"], "sAuth")

    restart_res = controller.action("sAuth", "pm2", "sAuth", "restart")
    assert restart_res["ok"] is True and restart_res["status"] == "online"
    assert pm2.calls[-1] == (["restart", "sAuth"], "sAuth")

    missing = controller.action("sAuth", "pm2", "ghost", "restart")
    assert missing["ok"] is False and "не найден" in missing["error"]
    # отсутствующий процесс не запускаем как новый
    assert len(pm2.calls) == 2

    pm2.available_flag = False
    ok, reason = controller.availability("pm2")
    assert ok is False and "pm2" in reason


async def test_process_service_controlled_push_actions_and_history(tmp_path):
    await init_db()
    pm = FakeProcessManager()
    events: list[tuple] = []

    def audit(action, /, **fields):
        events.append((action, fields))

    controller = FakeController()
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(
            name=unique_name("pushctl"),
            mode="push",
            control_type="windows_service",
            control_target="sAuthSvc",
        )
        service = ProcessService(
            session,
            pm,
            audit=audit,
            logs_dir=tmp_path,
            controller=controller,
        )
        result = await service.perform_action(svc.name, "restart")
        assert result["ok"] is True and result["status"] == "online"
        assert controller.calls[-1] == (
            svc.name,
            "windows_service",
            "sAuthSvc",
            "restart",
        )
        await session.refresh(svc)
        assert svc.status == "online"
        assert svc.last_control_at is not None
        history = list(
            (
                await session.scalars(
                    select(RestartHistory).where(RestartHistory.service_id == svc.id)
                )
            ).all()
        )
        assert len(history) == 1
        assert events[-1][0] == "process.action"
        assert events[-1][1]["method"] == "windows_service"

        stopped = await service.perform_action(svc.name, "stop")
        assert stopped["status"] == "stopped"
        await session.refresh(svc)
        assert svc.status == "stopped"

        # виртуальная строка процесса помечена как управляемая
        data = await service.list_processes()
        row = next(p for p in data["processes"] if p["name"] == svc.name)
        assert row["controllable"] is True
        assert row["control_type"] == "windows_service"
        assert row["control_target"] == "sAuthSvc"
        assert "control: windows_service sAuthSvc" in row["note"]

        # ошибка действия не меняет статус сервиса в БД
        controller.result = {
            "ok": False,
            "status": "errored",
            "method": "windows_service",
            "error": "access denied",
            "detail": "",
        }
        failed = await service.perform_action(svc.name, "start")
        assert failed["ok"] is False
        await session.refresh(svc)
        assert svc.status == "stopped"
        assert events[-1][1]["error"] == "access denied"

        # без control_type действие для push по-прежнему запрещено
        plain = await catalog.create(name=unique_name("pushplain"), mode="push")
        with pytest.raises(ValidationError, match="не управляется"):
            await service.perform_action(plain.name, "start")

        await catalog.delete(svc.id)
        await catalog.delete(plain.id)


def _store(tmp_path, **values) -> SettingsStore:
    return SettingsStore(
        lambda: tmp_path / ".env", defaults=DEFAULTS, environ=dict(values)
    )


class FakeNotifier:
    def __init__(self):
        self.statuses: list[tuple] = []
        self.incidents: list[tuple] = []

    def notify_service_status(self, service_name, old, new):
        self.statuses.append((service_name, old, new))

    def notify_incident_created(self, incident_id, service_name, summary):
        self.incidents.append((incident_id, service_name, summary))


async def test_health_monitor_respects_manual_stop_and_control_grace(tmp_path):
    await init_db()
    pm = FakeProcessManager()
    notifier = FakeNotifier()
    store = _store(
        tmp_path,
        SERVICE_HEARTBEAT_TTL="1",
        SERVICE_CONTROL_GRACE="60",
        AUTO_INCIDENT_ENABLED="1",
        AUTO_INCIDENT_COOLDOWN="300",
    )
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(
            name=unique_name("pushgrace"),
            mode="push",
            control_type="systemd",
            control_target="sAuth.service",
        )
        repo = ServiceRepository(session)
        old_hb = datetime.now(timezone.utc) - timedelta(seconds=30)
        await repo.apply_heartbeat(svc, {"cpu": 1}, now=old_hb)
        # ручной стоп: статус stopped, старый heartbeat не должен давать offline/инцидент
        svc.status = "stopped"
        svc.last_control_at = datetime.now(timezone.utc)
        await session.commit()
        monitor = ServiceHealthMonitor(
            notifier=notifier, settings_store=store, probe_fn=lambda url, timeout: True
        )
        try:
            await monitor.check_once()
            await session.refresh(svc)
            assert svc.status == "stopped"
            assert notifier.incidents == []

            # ручной рестарт: статус online, но heartbeat ещё старый — окно тишины
            svc.status = "online"
            svc.last_control_at = datetime.now(timezone.utc)
            await session.commit()
            await monitor.check_once()
            await session.refresh(svc)
            assert svc.status == "online"
            assert notifier.incidents == []

            # окно тишины истекло, heartbeat так и не пришёл — offline + инцидент
            svc.last_control_at = datetime.now(timezone.utc) - timedelta(seconds=120)
            await session.commit()
            await monitor.check_once()
            await session.refresh(svc)
            assert svc.status == "offline"
            assert len(notifier.incidents) == 1
        finally:
            await catalog.delete(svc.id)


def test_control_api_and_page(client, monkeypatch):
    from application import process_service as process_service_module

    fake = FakeController()
    monkeypatch.setattr(
        process_service_module, "get_service_controller", lambda: fake
    )
    name = unique_name("apictl")
    bad = client.post(
        "/api/services",
        json={"name": name, "mode": "push", "control_type": "windows_service"},
    )
    assert bad.status_code == 400, bad.text
    bad_target = client.post(
        "/api/services",
        json={
            "name": name,
            "mode": "push",
            "control_type": "windows_service",
            "control_target": "-bad",
        },
    )
    assert bad_target.status_code == 400
    created = client.post(
        "/api/services",
        json={
            "name": name,
            "mode": "push",
            "control_type": "windows_service",
            "control_target": "sAuthSvc",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["control_type"] == "windows_service"
    assert body["control_target"] == "sAuthSvc"
    service_id = body["id"]

    processes = client.get("/api/processes").json()["processes"]
    row = next(p for p in processes if p["name"] == name)
    assert row["controllable"] is True
    assert row["control_type"] == "windows_service"

    action = client.post(f"/api/processes/{name}/restart")
    assert action.status_code == 200, action.text
    assert action.json()["ok"] is True and action.json()["status"] == "online"
    assert fake.calls[-1] == (name, "windows_service", "sAuthSvc", "restart")

    # смена режима сбрасывает управление и снова запрещает действия
    patched = client.patch(
        f"/api/services/{service_id}",
        json={"mode": "external", "health_url": "http://127.0.0.1:9/health"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["control_type"] == "none"
    assert patched.json()["control_target"] == ""
    denied = client.post(f"/api/processes/{name}/start")
    assert denied.status_code == 400

    html = client.get("/").text
    assert 'id="svc-control-type"' in html
    assert 'id="svc-control-target"' in html
    assert client.delete(f"/api/services/{service_id}").status_code == 200
