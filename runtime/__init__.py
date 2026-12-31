"""Рантайм: управление дочерними процессами (AI Worker, локальная LLM, сервисы)."""

from .process import ManagedProcess, build_service_process
from .process_manager import (
    LOGS_DIR,
    ProcessManager,
    ProcessSupervisor,
    get_process_manager,
    pm2_processes,
    read_log_tail,
)

__all__ = [
    "LOGS_DIR",
    "ManagedProcess",
    "ProcessManager",
    "ProcessSupervisor",
    "build_service_process",
    "get_process_manager",
    "pm2_processes",
    "read_log_tail",
]
