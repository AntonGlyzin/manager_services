"""Общие константы IPC между веб-процессом и постоянным plugin_worker."""

from __future__ import annotations

WORKER_HOST = "127.0.0.1"
DEFAULT_PLUGIN_WORKER_PORT = 8765
WORKER_TITLE = "Plugin Worker (тяжёлые плагины)"

__all__ = [
    "DEFAULT_PLUGIN_WORKER_PORT",
    "WORKER_HOST",
    "WORKER_TITLE",
]
