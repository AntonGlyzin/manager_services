"""Фасад управления процессами: политика поверх managed- и pm2-бэкендов.

``ProcessSupervisor`` — единая точка для веб-слоя:
- реестр сервисов из БД и политики ``autostart``/``CORE_PROCESSES``;
- особые сценарии ``ai_worker`` (managed → pm2) и ``llama_server`` (локальная LLM);
- сводный статус процессов (pm2 + managed, без дублей) и статусы сервисов
  для реконсиляции с БД.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from app_config import get_settings_store
from app_paths import is_frozen, resolve_app_path

from .backends.managed import ManagedProcessBackend
from .backends.pm2 import Pm2Backend
from .process import LOGS_DIR, ROOT, ManagedProcess, build_service_process

# Имена процессов, которыми управляет сама веб-консоль (не сервисы из БД).
CORE_PROCESSES = ("ai_worker", "llama_server", "plugin_worker")


def _core_command(flag: str, module: str, args: List[str]) -> List[str]:
    """Команда запуска служебного Python-модуля (в frozen-exe — через сам exe).

    В собранном onefile ``sys.executable`` — это manager_services.exe, который
    не понимает ``-m module``; поэтому используем скрытые флаги run.py
    (``--ai-worker``, ``--plugin-worker``).
    """
    if is_frozen():
        return [sys.executable, flag, *args]
    return [sys.executable, "-m", module, *args]


class ProcessSupervisor:
    """Оркестратор управляемых процессов и процессов pm2."""

    def __init__(
        self,
        *,
        managed_backend: Optional[ManagedProcessBackend] = None,
        pm2_backend: Optional[Pm2Backend] = None,
        settings_store=None,
    ) -> None:
        self._lock = threading.RLock()
        self._managed = managed_backend or ManagedProcessBackend()
        self._pm2 = pm2_backend or Pm2Backend()
        self._settings = (
            settings_store if settings_store is not None else get_settings_store()
        )
        self._service_names: set = set()
        self._service_autostart: Dict[str, bool] = {}
        self._register_defaults()

    # --- регистрация ---
    def _register_defaults(self) -> None:
        logs = LOGS_DIR
        # Дочерние экземпляры frozen-exe не должны показывать boot-splash.
        child_env = {"PYINSTALLER_SUPPRESS_SPLASH_SCREEN": "1"}
        self._managed.add(
            ManagedProcess(
                name="ai_worker",
                title="AI Worker (очередь инцидентов)",
                command=_core_command("--ai-worker", "ai.worker", ["--loop"]),
                cwd=ROOT,
                env=dict(child_env),
                out_log=logs / "ai_worker.out.log",
                err_log=logs / "ai_worker.err.log",
            )
        )
        self._managed.add(
            ManagedProcess(
                name="plugin_worker",
                title="Plugin Worker (тяжёлые плагины)",
                command=_core_command(
                    "--plugin-worker", "application.plugin_worker", []
                ),
                cwd=ROOT,
                env=dict(child_env),
                out_log=logs / "plugin_worker.out.log",
                err_log=logs / "plugin_worker.err.log",
            )
        )
        self._refresh_llm_process()

    def refresh_llm_process(self) -> None:
        """Публично применить настройки локальной LLM (пути/порт) к процессу."""
        with self._lock:
            self._refresh_llm_process()

    def _refresh_llm_process(self) -> None:
        """Пересобрать команду llama-server из текущих настроек."""
        server = str(resolve_app_path(self._settings.get("LLAMA_SERVER_BIN")))
        model = str(resolve_app_path(self._settings.get("LLAMA_MODEL_PATH")))
        port = self._settings.get("LLAMA_PORT", "8080")
        gpu_layers = self._settings.get("LLAMA_GPU_LAYERS", "99")
        context = self._settings.get("LLAMA_CONTEXT", "4096")
        command = [
            server,
            "-m", model,
            "-ngl", str(gpu_layers),
            "-c", str(context),
            "--host", "127.0.0.1",
            "--port", str(port),
        ]
        old = self._managed.get("llama_server")
        if old is not None:
            if not old.is_running():
                old.command = command
                old.cwd = ROOT
            return
        self._managed.add(
            ManagedProcess(
                name="llama_server",
                title="Локальная LLM (llama-server)",
                command=command,
                out_log=LOGS_DIR / "llama-server.out.log",
                err_log=LOGS_DIR / "llama-server.err.log",
            )
        )

    # --- сервисы из БД ---
    def register_service(
        self,
        name: str,
        source_path: str,
        start_command: str = "",
        autostart: bool = False,
    ) -> ManagedProcess:
        """Зарегистрировать (или обновить) управляемый процесс сервиса."""
        if name in CORE_PROCESSES:
            raise ValueError(f"имя '{name}' зарезервировано для процесса консоли")
        with self._lock:
            new_proc = build_service_process(name, source_path, start_command or "")
            old = self._managed.get(name)
            if (
                old is not None
                and old.is_running()
                and old.command == new_proc.command
                and old.cwd == new_proc.cwd
            ):
                # команда не изменилась — не трогаем работающий процесс
                old.env = new_proc.env
                old.out_log = new_proc.out_log
                old.err_log = new_proc.err_log
                proc = old
            else:
                if old is not None:
                    old.stop()
                proc = new_proc
            self._managed.add(proc)
            self._service_names.add(name)
            self._service_autostart[name] = bool(autostart)
            return proc

    def unregister_service(self, name: str) -> None:
        """Остановить и убрать процесс сервиса (при удалении/переименовании)."""
        if name in CORE_PROCESSES:
            return
        with self._lock:
            self._service_names.discard(name)
            self._service_autostart.pop(name, None)
            proc = self._managed.remove(name)
            if proc is not None:
                proc.stop()

    def sync_services(self, services: List[dict]) -> int:
        """Привести список управляемых сервисов в соответствие с записями БД."""
        with self._lock:
            managed_items = [
                item
                for item in services
                if str(item.get("mode") or "managed") == "managed"
            ]
            actual = {str(item["name"]) for item in managed_items}
            for name in list(self._service_names):
                if name not in actual:
                    self.unregister_service(name)
            for item in managed_items:
                name = str(item["name"])
                if name in CORE_PROCESSES:
                    continue
                self.register_service(
                    name=name,
                    source_path=str(item.get("source_path") or ""),
                    start_command=str(item.get("start_command") or ""),
                    autostart=bool(item.get("autostart")),
                )
            return len(self._service_names)

    # --- жизненный цикл ---
    def autostart(self) -> None:
        """Запустить worker, локальную LLM (если local) и сервисы с autostart."""
        with self._lock:
            self._refresh_llm_process()
            pm2_names = {p["name"] for p in self._pm2.list_processes()}
            if self._settings.flag("AUTOSTART_WORKER", "1") and "ai_worker" not in pm2_names:
                proc = self._managed.get("ai_worker")
                if proc is not None:
                    proc.start()
            if self._settings.flag("AUTOSTART_WORKER", "1") and "plugin_worker" not in pm2_names:
                proc = self._managed.get("plugin_worker")
                if proc is not None:
                    proc.start()
            if (self._settings.get("LLM_PROVIDER", "external") == "local") and self._settings.flag(
                "AUTOSTART_LLM", "1"
            ):
                self.start_llama_if_possible()
            for name in sorted(self._service_names):
                if self._service_autostart.get(name) and name not in pm2_names:
                    proc = self._managed.get(name)
                    if proc is not None:
                        proc.start()

    def start_llama_if_possible(self) -> bool:
        """Запустить локальную LLM, если бинарь и модель существуют."""
        self._refresh_llm_process()
        proc = self._managed.get("llama_server")
        if proc is None:
            return False
        server = resolve_app_path(self._settings.get("LLAMA_SERVER_BIN"))
        model = resolve_app_path(self._settings.get("LLAMA_MODEL_PATH"))
        if not server.exists() or not model.exists():
            proc.last_error = (
                f"llama-server или модель не найдены: {server} / {model}"
            )
            return False
        return proc.start()

    def shutdown(self) -> None:
        """Остановить все управляемые процессы (при выходе веб-приложения)."""
        with self._lock:
            self._managed.stop_all()

    def get(self, name: str) -> Optional[ManagedProcess]:
        return self._managed.get(name)

    # --- действия из API ---
    def start(self, name: str) -> dict:
        with self._lock:
            if name == "llama_server":
                ok = self.start_llama_if_possible()
                proc = self._managed.get(name)
                status = proc.status() if proc is not None else {"name": name}
                if not ok and not status.get("error"):
                    status["error"] = "процесс не запустился"
                status["ok"] = ok
                return status
            if name == "ai_worker":
                proc = self._managed.get(name)
                pm2 = self._pm2.by_name().get("ai_worker")
                if pm2 and proc is not None and not proc.is_running():
                    return self._pm2.action(["start", "ai_worker"], name)
                if proc is None:
                    raise KeyError(name)
                return self._managed.start_process(proc)
            proc = self._managed.get(name)
            if proc is not None:
                return self._managed.start_process(proc)
            raise KeyError(name)

    def stop(self, name: str) -> dict:
        with self._lock:
            proc = self._managed.get(name)
            if proc is None:
                raise KeyError(name)
            return self._managed.stop_process(proc)

    def restart(self, name: str) -> dict:
        with self._lock:
            if name == "ai_worker":
                return self.restart_ai_worker()
            if name == "llama_server":
                proc = self._managed.get(name)
                if proc is None:
                    raise KeyError(name)
                proc.stop()
                time.sleep(0.2)
                ok = self.start_llama_if_possible()
                status = proc.status()
                if not ok:
                    status["error"] = proc.last_error or "не удалось запустить"
                status["ok"] = ok
                return status
            proc = self._managed.get(name)
            if proc is not None:
                return self._managed.restart_process(proc)
            raise KeyError(name)

    def restart_ai_worker(self) -> dict:
        """Перезапустить AI Worker: управляемый процесс → pm2 → запуск заново."""
        with self._lock:
            proc = self._managed.get("ai_worker")
            if proc is None:
                raise KeyError("ai_worker")
            info: dict = {"process": "ai_worker", "method": "managed", "ok": False}
            pm2 = self._pm2.by_name().get("ai_worker")
            if proc.is_running():
                info["ok"] = proc.restart()
            elif pm2 is not None:
                res = self._pm2.action(["restart", "ai_worker"], "ai_worker")
                res["method"] = "pm2"
                return res
            else:
                info["ok"] = proc.start()
            status = proc.status()
            status.update(
                {
                    "method": info["method"],
                    "ok": info["ok"] or status["status"] == "online",
                }
            )
            return status

    # --- статусы ---
    def status(self) -> List[dict]:
        """Сводный список процессов: pm2 + управляемые (без дублей)."""
        with self._lock:
            items: List[dict] = []
            pm2 = self._pm2.list_processes()
            pm2_names = {p["name"] for p in pm2}
            items.extend(pm2)
            for name, proc in self._managed.items():
                if name in pm2_names:
                    continue
                st = proc.status()
                if name == "llama_server" and self._settings.get("LLM_PROVIDER", "external") != "local":
                    st["status"] = "disabled"
                    st["note"] = "провайдер LLM = external"
                if name == "llama_server":
                    st["title"] = "Локальная LLM (llama-server)"
                if name == "plugin_worker" and st.get("status") != "online":
                    st["note"] = "запускается автоматически при первом тяжёлом плагине"
                if name in self._service_names:
                    st["kind"] = "service"
                items.append(st)
            return items

    def service_statuses(self) -> Dict[str, str]:
        """Текущие статусы сервисов из БД (для реконсиляции с ``Service.status``)."""
        with self._lock:
            pm2_map = self._pm2.by_name()
            result: Dict[str, str] = {}
            for name in self._service_names:
                if name in pm2_map:
                    raw = str(pm2_map[name].get("status") or "unknown")
                    result[name] = "online" if raw == "online" else raw
                    continue
                proc = self._managed.get(name)
                if proc is not None:
                    result[name] = str(proc.status().get("status") or "unknown")
            return result


_process_manager: Optional[ProcessSupervisor] = None
_process_manager_lock = threading.Lock()


def get_process_manager() -> ProcessSupervisor:
    """Глобальный менеджер процессов (один на процесс веб-приложения)."""
    global _process_manager
    with _process_manager_lock:
        if _process_manager is None:
            _process_manager = ProcessSupervisor()
        return _process_manager
