"""Тесты управления push-сервисами по имени службы/процесса (без PID)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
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
    build_pid_launch,
    normalize_control_type,
    query_process_identity,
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
        self.last_kwargs: dict = {}
        self.result = result or {
            "ok": True,
            "status": "online",
            "method": "windows_service",
            "error": "",
            "detail": "",
        }

    def action(self, service_name, control_type, control_target, action, **kwargs):
        self.calls.append((service_name, control_type, control_target, action))
        self.last_kwargs = dict(kwargs)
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
    assert 'value="pid"' in html
    assert client.delete(f"/api/services/{service_id}").status_code == 200


def test_process_identity_helpers_match_between_client_and_server():
    import manager_client as mc

    pid = os.getpid()
    info = query_process_identity(pid)
    assert info["exists"] is True and not info["error"]
    client_start = mc.process_start_time()
    assert client_start is not None and info["start_time"] is not None
    assert abs(client_start - info["start_time"]) <= 1.0
    client_exe = mc.process_executable()
    assert client_exe and info["executable"]
    assert os.path.normcase(os.path.normpath(client_exe)) == os.path.normcase(
        os.path.normpath(info["executable"])
    )
    missing = query_process_identity(99_999_999)
    assert missing["exists"] is False


def test_build_pid_launch_and_pid_controller_stop_restart(tmp_path):
    launch = build_pid_launch("svc_pid", start_command="python -m app")
    assert launch["command"] == ["python", "-m", "app"]
    with pytest.raises(ValueError, match="source_path"):
        build_pid_launch("svc_pid", "", "")
    missing = tmp_path / "nope"
    with pytest.raises(ValueError, match="не найден"):
        build_pid_launch("svc_pid", str(missing), "")
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    from_dir = build_pid_launch("svc_pid", str(app_dir), "")
    assert from_dir["command"][-1] == "main.py"
    assert from_dir["cwd"] == str(app_dir)

    states = {
        "exists": True,
        "start_time": 100.0,
        "executable": r"C:\svc\app.exe",
        "error": "",
    }
    events: list[tuple] = []

    def identity(pid):
        events.append(("identity", pid))
        return dict(states)

    def terminate(pid, timeout):
        events.append(("terminate", pid, timeout))
        states["exists"] = False
        return ""

    class FakeProc:
        pid = 5678

    def popen(cmd, **kwargs):
        events.append(("popen", cmd, kwargs))
        return FakeProc()

    controller = ServiceController(
        identity_fn=identity,
        terminate_fn=terminate,
        popen=popen,
        hostname_fn=lambda: "host1",
        logs_dir=tmp_path,
        platform_name="nt",
        sleep=lambda _: None,
        settings_store=SimpleNamespace(
            get=lambda key, default=None: (
                "all_jsonl" if key == "PID_LAUNCH_LOG_MODE" else default
            )
        ),
    )
    heartbeat = {
        "pid": 4321,
        "hostname": "host1",
        "process_start_time": 100.0,
        "executable": r"C:\svc\app.exe",
    }

    # stop: идентичность совпала → процесс завершён
    res = controller.action(
        "svc_pid", "pid", "", "stop", heartbeat=heartbeat
    )
    assert res["ok"] is True and res["status"] == "stopped"
    assert res["pid"] == 4321 and res["method"] == "pid"
    assert any(e[0] == "terminate" and e[1] == 4321 for e in events)

    # restart: старый процесс завершён, затем запущен новый по launch
    states.update(
        {"exists": True, "start_time": 100.0, "executable": r"C:\svc\app.exe"}
    )
    (tmp_path / "svc_pid.out.log").write_text("old raw\n", encoding="utf-8")
    (tmp_path / "svc_pid.err.log").write_text("old raw\n", encoding="utf-8")
    events.clear()
    launch = {"command": ["python", "main.py"], "cwd": str(app_dir)}
    res = controller.action(
        "svc_pid",
        "pid",
        "",
        "restart",
        heartbeat=heartbeat,
        launch=launch,
    )
    assert res["ok"] is True and res["status"] == "online"
    assert res["pid"] == 5678
    kinds = [e[0] for e in events]
    assert "terminate" in kinds and "popen" in kinds
    assert kinds.index("terminate") < kinds.index("popen")
    popen_event = next(e for e in events if e[0] == "popen")
    assert popen_event[1] == ["python", "main.py"]
    assert popen_event[2]["cwd"] == str(app_dir)
    popen_env = popen_event[2]["env"]
    assert popen_env["SERVICE_NAME"] == "svc_pid"
    assert "supervisor" in popen_env["PYTHONPATH"].lower()
    assert popen_env["PROJECT_ROOT"]
    assert popen_env["MANAGER_CLIENT_STDIO_SUPERVISED"] == "1"
    # чистый старт: старые raw-строки не остаются в JSONL-файлах
    assert (tmp_path / "svc_pid.out.log").read_text(encoding="utf-8") == ""
    assert (tmp_path / "svc_pid.err.log").read_text(encoding="utf-8") == ""

    # нативный exe: sitecustomize не работает, raw-потоки в отдельные файлы
    events.clear()
    res = controller.action(
        "svc_pid",
        "pid",
        "",
        "start",
        heartbeat={"pid": 4321, "hostname": "host1", "process_start_time": 100.0, "executable": r"C:\svc\app.exe"},
        launch={"command": [r"C:\svc\native.exe"], "cwd": str(tmp_path)},
    )
    assert res["ok"] is True
    native_event = next(e for e in events if e[0] == "popen")
    assert native_event[2]["env"].get("MANAGER_CLIENT_STDIO_SUPERVISED") is None
    assert (tmp_path / "svc_pid.stdio.out.log").exists()
    assert (tmp_path / "svc_pid.stdio.err.log").exists()


def test_pid_launch_default_errors_mode_uses_push_and_rotating_stdio(tmp_path):
    seen: dict = {}

    class FakeProc:
        pid = 777

    def popen(cmd, **kwargs):
        seen["env"] = kwargs["env"]
        seen["stdout"] = kwargs["stdout"]
        seen["stderr"] = kwargs["stderr"]
        return FakeProc()

    controller = ServiceController(
        identity_fn=lambda pid: {"exists": False, "start_time": None, "executable": "", "error": ""},
        terminate_fn=lambda pid, timeout: "",
        popen=popen,
        hostname_fn=lambda: "host1",
        logs_dir=tmp_path,
        platform_name="nt",
        sleep=lambda _: None,
        settings_store=SimpleNamespace(get=lambda key, default=None: default),
    )
    res = controller.action(
        "svc_push",
        "pid",
        "",
        "start",
        heartbeat={},
        launch={"command": ["python", "main.py"], "cwd": str(tmp_path)},
    )
    assert res["ok"] is True and res["status"] == "online"
    env = seen["env"]
    # push_errors: manager-client активен (без supervised-флага), а raw-потоки
    # пишет sitecustomize в ротируемые файлы; менеджер их не держит открытыми.
    assert env.get("MANAGER_CLIENT_STDIO_SUPERVISED") is None
    assert "supervisor" in env.get("PYTHONPATH", "").lower()
    assert env["SUPERVISOR_STDIO_MODE"] == "raw_rotate"
    assert env["SUPERVISOR_STDIO_OUT_PATH"].endswith("svc_push.stdio.out.log")
    assert env["SUPERVISOR_STDIO_ERR_PATH"].endswith("svc_push.stdio.err.log")
    assert env["SUPERVISOR_STDIO_MAX_BYTES"] == str(5 * 1024 * 1024)
    assert env["SUPERVISOR_STDIO_BACKUP_COUNT"] == "2"
    assert seen["stdout"] == subprocess.DEVNULL
    assert seen["stderr"] == subprocess.DEVNULL
    assert (tmp_path / "svc_push.stdio.out.log").exists()
    assert (tmp_path / "svc_push.stdio.err.log").exists()


def test_sitecustomize_raw_rotate_limits_stdio_size(tmp_path):
    from app_paths import SUPERVISOR_DIR

    script = tmp_path / "write_logs.py"
    script.write_text(
        "import sys\n"
        "for i in range(6):\n"
        "    print('x' * 30)\n"
        "    sys.stderr.write('e' * 30 + '\\n')\n",
        encoding="utf-8",
    )
    out_path = tmp_path / "svc_rot.stdio.out.log"
    err_path = tmp_path / "svc_rot.stdio.err.log"
    env = os.environ.copy()
    env.update(
        {
            "PYTHONPATH": str(SUPERVISOR_DIR),
            "PROJECT_ROOT": str(tmp_path),
            "SERVICE_NAME": "svc_rot",
            "SUPERVISOR_STDIO_MODE": "raw_rotate",
            "SUPERVISOR_STDIO_OUT_PATH": str(out_path),
            "SUPERVISOR_STDIO_ERR_PATH": str(err_path),
            "SUPERVISOR_STDIO_MAX_BYTES": "45",
            "SUPERVISOR_STDIO_BACKUP_COUNT": "1",
        }
    )
    proc = subprocess.run(
        [sys.executable, str(script)],
        env=env,
        cwd=str(tmp_path),
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    for path in (out_path, err_path, Path(f"{out_path}.1"), Path(f"{err_path}.1")):
        assert path.exists(), path
    for path in (out_path, err_path, Path(f"{out_path}.1"), Path(f"{err_path}.1")):
        assert path.stat().st_size <= 45


def test_log_ingest_repairs_nul_prefix(tmp_path):
    from application.log_ingest import LogIngestService
    from runtime.logs import read_log_tail

    path = tmp_path / "svc_nul.err.log"
    old = json.dumps(
        {"ts": "2027-01-02T08:00:00+03:00", "level": "ERROR", "service": "svc_nul", "stream": "stderr", "msg": "old"}
    )
    path.write_bytes(b"\x00" * 50 + (old + "\n").encode("utf-8"))
    assert "\x00" not in read_log_tail(path, 10)
    store = SettingsStore(
        lambda: tmp_path / ".env", defaults=DEFAULTS, environ={}
    )
    service = LogIngestService(logs_dir=tmp_path, settings_store=store)
    result = service.append("svc_nul", {"level": "ERROR", "msg": "new"})
    assert result["ok"] is True
    data = path.read_bytes()
    assert b"\x00" not in data
    lines = [
        json.loads(line)
        for line in data.decode("utf-8").splitlines()
        if line.strip()
    ]
    assert [line["msg"] for line in lines] == ["old", "new"]


def test_pid_controller_refuses_unsafe_actions(tmp_path):
    states = {
        "exists": True,
        "start_time": 100.0,
        "executable": r"C:\svc\app.exe",
        "error": "",
    }
    terminated: list[int] = []
    launched: list[list[str]] = []

    class FakeProc:
        pid = 900

    controller = ServiceController(
        identity_fn=lambda pid: dict(states),
        terminate_fn=lambda pid, timeout: (terminated.append(pid), "")[1],
        popen=lambda cmd, **kw: (launched.append(list(cmd)), FakeProc())[1],
        hostname_fn=lambda: "host1",
        logs_dir=tmp_path,
        platform_name="nt",
        sleep=lambda _: None,
    )
    base_hb = {
        "pid": 4321,
        "hostname": "host1",
        "process_start_time": 100.0,
        "executable": r"C:\svc\app.exe",
    }
    launch = {"command": ["python", "main.py"], "cwd": str(tmp_path)}

    # другая машина — PID adopt запрещён
    remote = dict(base_hb, hostname="other-host")
    res = controller.action("svc_pid", "pid", "", "stop", heartbeat=remote)
    assert res["ok"] is False and "другой машины" in res["error"]
    assert terminated == []

    # старый клиент без идентичности процесса — отказ
    old_client = {"pid": 4321, "hostname": "host1"}
    res = controller.action("svc_pid", "pid", "", "stop", heartbeat=old_client)
    assert res["ok"] is False and "идентичности" in res["error"]
    assert terminated == []

    # PID переиспользован (другое время старта) — не убиваем
    states["start_time"] = 200.0
    res = controller.action("svc_pid", "pid", "", "stop", heartbeat=base_hb)
    assert res["ok"] is False and "не совпадает" in res["error"]
    assert terminated == []

    # другой исполняемый файл — тоже отказ
    states["start_time"] = 100.0
    states["executable"] = r"C:\other\app.exe"
    res = controller.action("svc_pid", "pid", "", "restart", heartbeat=base_hb, launch=launch)
    assert res["ok"] is False and "не совпадает" in res["error"]
    assert terminated == [] and launched == []

    # restart/start без команды запуска — отказ, старый процесс не трогаем
    states["executable"] = r"C:\svc\app.exe"
    res = controller.action(
        "svc_pid",
        "pid",
        "",
        "restart",
        heartbeat=base_hb,
        launch=None,
        launch_error="для start/restart нужен source_path или start_command",
    )
    assert res["ok"] is False and "source_path" in res["error"]
    assert terminated == [] and launched == []

    # процесс уже не запущен — stop идемпотентен
    states["exists"] = False
    res = controller.action("svc_pid", "pid", "", "stop", heartbeat=base_hb)
    assert res["ok"] is True and res["status"] == "stopped"
    assert "уже не запущен" in res["detail"]

    # start без запущенного процесса — запускаем по команде
    res = controller.action("svc_pid", "pid", "", "start", heartbeat=base_hb, launch=launch)
    assert res["ok"] is True and res["status"] == "online" and res["pid"] == 900
    assert launched == [["python", "main.py"]]

    # уже запущенный и совпавший процесс повторно не стартуем
    states["exists"] = True
    launched.clear()
    res = controller.action("svc_pid", "pid", "", "start", heartbeat=base_hb, launch=launch)
    assert res["ok"] is True and "уже запущен" in res["detail"]
    assert launched == []

    # остановить без pid в heartbeat нельзя
    res = controller.action("svc_pid", "pid", "", "stop", heartbeat={})
    assert res["ok"] is False and "нет pid" in res["error"]

    # устаревший heartbeat старого клиента, а PID уже не существует:
    # stop идемпотентен, start/restart запускают новый процесс
    states["exists"] = False
    old_client = {"pid": 4321, "hostname": "host1"}
    res = controller.action("svc_pid", "pid", "", "stop", heartbeat=old_client)
    assert res["ok"] is True and res["status"] == "stopped"
    assert "не найден локально" in res["detail"]

    launched.clear()
    res = controller.action(
        "svc_pid", "pid", "", "start", heartbeat=old_client, launch=launch
    )
    assert res["ok"] is True and res["status"] == "online" and res["pid"] == 900
    assert launched == [["python", "main.py"]]

    # если PID старого клиента ещё существует — не убиваем и не дублируем
    states["exists"] = True
    launched.clear()
    res = controller.action(
        "svc_pid", "pid", "", "restart", heartbeat=old_client, launch=launch
    )
    assert res["ok"] is False and "существует локально" in res["error"]
    assert terminated == [] and launched == []


async def test_service_catalog_pid_control_and_launch_fields():
    await init_db()
    pm = FakeProcessManager()
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        name = unique_name("pidcat")
        with pytest.raises(ValidationError, match="control_target"):
            await catalog.create(
                name=name, mode="push", control_type="pid", control_target="x"
            )
        svc = await catalog.create(
            name=name,
            mode="push",
            control_type="pid",
            source_path=" C:/svc ",
            start_command=" python main.py ",
        )
        assert svc.control_type == "pid"
        assert svc.control_target == ""
        assert svc.source_path == "C:/svc"
        assert svc.start_command == "python main.py"
        assert svc.autostart is False

        # переключение на управление по имени очищает команду запуска
        upd = await catalog.update(
            svc.id, control_type="windows_service", control_target="Svc"
        )
        assert upd.control_type == "windows_service"
        assert upd.control_target == "Svc"
        assert upd.source_path == "" and upd.start_command == ""

        # обратно на pid можно задать команду запуска
        upd2 = await catalog.update(
            svc.id, control_type="pid", start_command="python app.py"
        )
        assert upd2.control_type == "pid" and upd2.control_target == ""
        assert upd2.start_command == "python app.py"
        await catalog.delete(svc.id)


async def test_process_service_pid_adopt_passes_heartbeat_and_launch(tmp_path):
    await init_db()
    pm = FakeProcessManager()
    controller = FakeController()
    controller.result = {
        "ok": True,
        "status": "online",
        "method": "pid",
        "error": "",
        "detail": "",
    }
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, pm)
        svc = await catalog.create(
            name=unique_name("pushpid"),
            mode="push",
            control_type="pid",
            start_command="python app.py",
        )
        svc.heartbeat_payload = json.dumps(
            {
                "pid": 4321,
                "hostname": "host1",
                "process_start_time": 100.0,
                "executable": r"C:\svc\app.exe",
            }
        )
        svc.last_heartbeat_at = datetime.now(timezone.utc)
        await session.commit()
        service = ProcessService(
            session, pm, logs_dir=tmp_path, controller=controller
        )
        res = await service.perform_action(svc.name, "restart")
        assert res["ok"] is True and res["status"] == "online"
        assert controller.calls[-1] == (svc.name, "pid", "", "restart")
        assert controller.last_kwargs["heartbeat"]["pid"] == 4321
        assert controller.last_kwargs["launch"]["command"] == ["python", "app.py"]
        assert controller.last_kwargs["launch_error"] == ""
        await session.refresh(svc)
        assert svc.status == "online" and svc.last_control_at is not None

        data = await service.list_processes()
        row = next(p for p in data["processes"] if p["name"] == svc.name)
        assert row["controllable"] is True
        assert row["control_type"] == "pid"
        assert row["control_target"] == ""
        assert "control: pid" in row["note"]
        await catalog.delete(svc.id)
