"""Совместимый фасад ``runtime`` (реализация — ``runtime.supervisor``/``runtime.backends``).

Существующий код и тесты импортируют ``ProcessManager``, ``get_process_manager``,
``pm2_processes``, ``read_log_tail`` и ``ManagedProcess`` отсюда — оставляем
прежние имена, чтобы не ломать контракт.
"""

from __future__ import annotations

from .backends.pm2 import Pm2Backend, invalidate_pm2_cache, pm2_processes
from .logs import read_log_tail
from .process import (
    DEFAULT_ENTRYPOINTS,
    LOGS_DIR,
    ROOT,
    SUPERVISOR_DIR,
    ManagedProcess,
    build_service_process,
    split_command,
)
from .supervisor import (
    CORE_PROCESSES,
    ProcessSupervisor,
    get_process_manager,
)

# Историческое имя: фасад управления процессами теперь называется ProcessSupervisor.
ProcessManager = ProcessSupervisor

__all__ = [
    "CORE_PROCESSES",
    "DEFAULT_ENTRYPOINTS",
    "LOGS_DIR",
    "ManagedProcess",
    "Pm2Backend",
    "ProcessManager",
    "ProcessSupervisor",
    "ROOT",
    "SUPERVISOR_DIR",
    "build_service_process",
    "get_process_manager",
    "invalidate_pm2_cache",
    "pm2_processes",
    "read_log_tail",
    "split_command",
]
