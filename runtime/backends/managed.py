"""Бэкенд managed-процессов: реестр дочерних процессов веб-приложения."""

from __future__ import annotations

import time
from typing import Dict, List, Optional

from ..process import ManagedProcess
from .base import ProcessBackend


class ManagedProcessBackend(ProcessBackend):
    """Реестр ``ManagedProcess`` и операции запуска/остановки/рестарта."""

    name = "managed"

    def __init__(self) -> None:
        self._processes: Dict[str, ManagedProcess] = {}

    def available(self) -> bool:
        return True

    # --- реестр ---
    def get(self, name: str) -> Optional[ManagedProcess]:
        return self._processes.get(name)

    def add(self, proc: ManagedProcess) -> ManagedProcess:
        self._processes[proc.name] = proc
        return proc

    def remove(self, name: str) -> Optional[ManagedProcess]:
        return self._processes.pop(name, None)

    def items(self):
        return self._processes.items()

    def values(self):
        return self._processes.values()

    def __contains__(self, name: str) -> bool:
        return name in self._processes

    def list_processes(self) -> List[dict]:
        return [proc.status() for proc in self._processes.values()]

    # --- действия ---
    def start_process(self, proc: ManagedProcess) -> dict:
        """Запустить процесс (общий путь для сервисов и worker)."""
        if not proc.command:
            if not proc.last_error:
                proc.last_error = "команда запуска не определена"
            status = proc.status()
            status["ok"] = False
            return status
        ok = proc.start()
        status = proc.status()
        status["ok"] = ok or status["status"] == "online"
        if not status["ok"] and not status.get("error"):
            status["error"] = "процесс не запустился"
        return status

    def stop_process(self, proc: ManagedProcess) -> dict:
        proc.stop()
        return proc.status()

    def restart_process(self, proc: ManagedProcess) -> dict:
        if not proc.command:
            return self.start_process(proc)
        proc.stop()
        time.sleep(0.2)
        return self.start_process(proc)

    def stop_all(self) -> None:
        for proc in self._processes.values():
            proc.stop()
