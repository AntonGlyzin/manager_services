"""Тесты рантайма: состояния процесса, managed/pm2-бэкенды, супервизор, реконсиляция."""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

import pytest

from application.process_service import ProcessService
from application.service_catalog import ServiceCatalog
from application.status_reconciler import StatusReconciler
from db.repositories import ServiceRepository
from db.session import SessionLocal, init_db
from runtime import LOGS_DIR, ProcessManager, ProcessSupervisor, get_process_manager, read_log_tail
from runtime.lifecycle import (
    InvalidTransition,
    ProcessState,
    can_transition,
    resolve_state,
    transition,
)
from runtime.process import ManagedProcess, build_service_process
from tests.test_app_factory import FakeManager


def _unique(prefix: str = "rt") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


class FakePm2Backend:
    """Фейковый pm2-бэкенд с записью действий."""

    name = "pm2"

    def __init__(self, items: list[dict] | None = None) -> None:
        self.items = list(items or [])
        self.calls: list[tuple] = []

    def available(self) -> bool:
        return True

    def list_processes(self, max_age: float = 2.0) -> list[dict]:
        return list(self.items)

    def by_name(self) -> dict[str, dict]:
        return {p["name"]: p for p in self.items}

    def action(self, args: list[str], name: str) -> dict:
        self.calls.append((args, name))
        return {
            "name": name,
            "title": f"pm2: {name}",
            "source": "pm2",
            "status": "online",
            "ok": True,
            "method": "pm2",
            "detail": "",
        }


def test_lifecycle_transitions_and_resolve_state():
    assert resolve_state(running=True) == ProcessState.ONLINE
    assert resolve_state(running=False) == ProcessState.STOPPED
    assert resolve_state(running=False, exit_code=0) == ProcessState.STOPPED
    assert resolve_state(running=False, exit_code=3) == ProcessState.ERRORED
    assert (
        resolve_state(running=False, last_error="boom", proc_present=False)
        == ProcessState.ERRORED
    )
    assert (
        resolve_state(running=False, exit_code=0, last_error="old", proc_present=True)
        == ProcessState.STOPPED
    )

    assert can_transition(ProcessState.ONLINE, ProcessState.STOPPING)
    assert transition(ProcessState.STOPPED, ProcessState.STARTING) == ProcessState.STARTING
    assert transition(ProcessState.STARTING, ProcessState.ONLINE) == ProcessState.ONLINE
    assert not can_transition(ProcessState.STOPPED, ProcessState.ONLINE)
    with pytest.raises(InvalidTransition):
        transition(ProcessState.STOPPED, ProcessState.ONLINE)


def test_managed_process_start_stop_and_failure(tmp_path: Path):
    script = tmp_path / "sleeper.py"
    script.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    proc = ManagedProcess(
        name="rt-sleeper",
        title="sleeper",
        command=[sys.executable, str(script)],
        cwd=tmp_path,
        out_log=tmp_path / "out.log",
        err_log=tmp_path / "err.log",
    )
    assert proc.state == ProcessState.STOPPED
    assert proc.start() is True
    try:
        assert proc.is_running()
        status = proc.status()
        assert status["status"] == "online"
        assert status["pid"]
        assert proc.state == ProcessState.ONLINE
    finally:
        assert proc.stop() is True
    assert proc.status()["status"] == "stopped"
    assert proc.state == ProcessState.STOPPED

    bad = ManagedProcess(
        name="rt-bad",
        title="bad",
        command=[str(tmp_path / "no_such_executable.exe")],
        cwd=tmp_path,
        out_log=tmp_path / "bad.out.log",
        err_log=tmp_path / "bad.err.log",
    )
    assert bad.start() is False
    status = bad.status()
    assert status["status"] == "errored"
    assert "FileNotFoundError" in status["error"]
    assert bad.state == ProcessState.ERRORED


def test_managed_process_detects_crash(tmp_path: Path):
    script = tmp_path / "crash.py"
    script.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    proc = ManagedProcess(
        name="rt-crash",
        title="crash",
        command=[sys.executable, str(script)],
        cwd=tmp_path,
        out_log=tmp_path / "crash.out.log",
        err_log=tmp_path / "crash.err.log",
    )
    assert proc.start() is True
    deadline = time.time() + 5
    while proc.is_running() and time.time() < deadline:
        time.sleep(0.05)
    status = proc.status()
    assert status["status"] == "errored"
    assert "кодом 3" in status["error"]
    assert status["pid"] is None
    assert proc.state == ProcessState.ERRORED


def test_build_service_process(tmp_path: Path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    proc = build_service_process("svc_build", str(app_dir))
    assert proc.command == [sys.executable, "main.py"]
    assert proc.cwd == app_dir
    assert proc.env["SERVICE_NAME"] == "svc_build"
    assert "PYTHONPATH" in proc.env and proc.env["PROJECT_ROOT"]

    missing = build_service_process("svc_missing", str(tmp_path / "nope"))
    assert missing.state == ProcessState.ERRORED
    assert "не найден" in missing.last_error

    explicit = build_service_process(
        "svc_cmd", str(app_dir), start_command='"python" -c "pass"'
    )
    assert explicit.command == ["python", "-c", "pass"]
    assert explicit.cwd == app_dir
    assert explicit.last_error == ""


def test_supervisor_register_start_status_and_cleanup():
    pm2 = FakePm2Backend()
    sup = ProcessSupervisor(pm2_backend=pm2)
    assert sup.get("ai_worker") is not None
    assert sup.get("llama_server") is not None
    assert ProcessManager is ProcessSupervisor
    assert isinstance(get_process_manager(), ProcessSupervisor)
    assert len(sup.status()) >= 2

    name = _unique("svc")
    script = Path(__file__).resolve().parent.parent / "data" / f"_rt_{name}.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    proc = sup.register_service(name, str(script))
    assert proc.command == [sys.executable, str(script)]
    try:
        assert sup.service_statuses()[name] == "stopped"
        result = sup.start(name)
        assert result["ok"] is True and result["status"] == "online"
        assert sup.service_statuses()[name] == "online"
        items = sup.status()
        assert any(p["name"] == name and p.get("kind") == "service" for p in items)
        with pytest.raises(ValueError, match="зарезервировано"):
            sup.register_service("ai_worker", "")
    finally:
        sup.stop(name)
        assert sup.service_statuses()[name] == "stopped"
        sup.unregister_service(name)
        assert name not in sup.service_statuses()
        for suffix in ("out", "err"):
            (LOGS_DIR / f"{name}.{suffix}.log").unlink(missing_ok=True)
        script.unlink(missing_ok=True)


def test_supervisor_frozen_commands_use_exe_hidden_flags(monkeypatch):
    """В frozen-exe воркеры запускаются тем же exe со скрытыми флагами."""
    import runtime.supervisor as supervisor_mod

    monkeypatch.setattr(supervisor_mod, "is_frozen", lambda: True)
    sup = ProcessSupervisor(pm2_backend=FakePm2Backend())
    ai = sup.get("ai_worker")
    plugin = sup.get("plugin_worker")
    assert ai is not None and plugin is not None
    assert ai.command == [sys.executable, "--ai-worker", "--loop"]
    assert plugin.command == [sys.executable, "--plugin-worker"]
    assert ai.env.get("PYINSTALLER_SUPPRESS_SPLASH_SCREEN") == "1"
    assert plugin.env.get("PYINSTALLER_SUPPRESS_SPLASH_SCREEN") == "1"
    svc = sup.register_service("svc_splash", str(Path(__file__).resolve()))
    assert svc.env.get("PYINSTALLER_SUPPRESS_SPLASH_SCREEN") == "1"


def test_frozen_service_process_uses_python_script_flag(tmp_path, monkeypatch):
    import runtime.process as process_mod

    app_dir = tmp_path / "svc"
    app_dir.mkdir()
    entry = app_dir / "main.py"
    entry.write_text("print('ok')\n", encoding="utf-8")
    single = tmp_path / "single.py"
    single.write_text("print('single')\n", encoding="utf-8")
    monkeypatch.setattr(process_mod, "is_frozen", lambda: True)
    proc_dir = process_mod.build_service_process("svc_frozen_dir", str(app_dir))
    assert proc_dir.command == [sys.executable, "--python-script", "main.py"]
    proc_file = process_mod.build_service_process("svc_frozen_file", str(single))
    assert proc_file.command == [sys.executable, "--python-script", str(single)]


def test_builtin_plugin_discovery_falls_back_when_pkgutil_empty(monkeypatch):
    """В onefile pkgutil не видит PYZ-модули — срабатывает статический список."""
    import plugins as plugins_pkg

    monkeypatch.setattr(plugins_pkg.pkgutil, "iter_modules", lambda *a, **k: [])
    try:
        plugins_pkg.discover_plugins(force=True)
        available = {p["name"] for p in plugins_pkg.list_plugins()}
    finally:
        plugins_pkg.discover_plugins(force=True)
    assert {
        "collect_logs",
        "rag_index",
        "rag_search",
        "rag_eval",
        "llm_check",
    } <= available


def test_supervisor_merges_pm2_and_prefers_pm2_for_worker(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "external")
    pm2 = FakePm2Backend(
        [
            {"name": "ai_worker", "source": "pm2", "status": "online"},
            {"name": "svc_pm2", "source": "pm2", "status": "online"},
        ]
    )
    sup = ProcessSupervisor(pm2_backend=pm2)
    pm2_service = sup.register_service("svc_pm2", "")
    try:
        items = sup.status()
        worker = [p for p in items if p["name"] == "ai_worker"]
        assert len(worker) == 1 and worker[0]["source"] == "pm2"
        llama = next(p for p in items if p["name"] == "llama_server")
        assert llama["status"] == "disabled"
        assert "external" in llama["note"]
        assert sup.service_statuses()["svc_pm2"] == "online"

        result = sup.restart_ai_worker()
        assert result["method"] == "pm2"
        assert pm2.calls[-1] == (["restart", "ai_worker"], "ai_worker")
        start_result = sup.start("ai_worker")
        assert start_result["method"] == "pm2"
        assert pm2.calls[-1] == (["start", "ai_worker"], "ai_worker")
    finally:
        sup.unregister_service("svc_pm2")
        assert pm2_service is not None


async def test_status_reconciliation_updates_db():
    await init_db()
    pm2 = FakePm2Backend()
    sup = ProcessSupervisor(pm2_backend=pm2)
    name = _unique("rec")
    async with SessionLocal() as session:
        catalog = ServiceCatalog(session, sup)
        svc = await catalog.create(name=name, source_path="")
        try:
            # без source_path процесс помечен errored — реконсиляция переносит это в БД
            reconciler = StatusReconciler(sup, session_factory=SessionLocal)
            changed = await reconciler.reconcile_once()
            assert changed >= 1
            await session.refresh(svc)
            assert svc.status == "errored"

            # повторный проход без изменений ничего не пишет
            assert await ServiceRepository(session).sync_statuses({name: "errored"}) == 0
            assert await ServiceRepository(session).sync_statuses({}) == 0

            # список процессов тоже реконсилирует статус (например, после ручной правки)
            svc.status = "unknown"
            await session.commit()
            service = ProcessService(session, sup, logs_dir=Path(LOGS_DIR))
            data = await service.list_processes()
            assert any(p["name"] == name for p in data["processes"])
            await session.refresh(svc)
            assert svc.status == "errored"
        finally:
            await catalog.delete(svc.id)


async def test_reconciler_tolerates_manager_without_statuses():
    reconciler = StatusReconciler(FakeManager())
    assert await reconciler.reconcile_once() == 0


def test_read_log_tail(tmp_path: Path):
    path = tmp_path / "x.log"
    path.write_text("".join(f"line{i}\n" for i in range(10)), encoding="utf-8")
    assert read_log_tail(path, 3) == "line7\nline8\nline9\n"
    assert read_log_tail(tmp_path / "missing.log") == ""
