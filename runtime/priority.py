"""Понижение приоритета фоновых потоков (чтобы веб-консоль оставалась отзывчивой).

Тяжёлые задачи (RAG-оценка, переиндексация, сбор логов) выполняются в потоках
внутри процесса веб-приложения. На Windows/Linux понижаем приоритет только
текущего потока, не трогая весь процесс: HTTP-цикл uvicorn продолжает
обслуживать запросы, пока фоновый поток считает эмбеддинги/реранкинг.
"""

from __future__ import annotations

import os
import threading
from typing import Callable, Optional

Restorer = Callable[[], None]


def lower_current_thread_priority() -> Optional[Restorer]:
    """Понизить приоритет текущего потока; вернуть функцию восстановления."""
    try:
        if os.name == "nt":
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.GetCurrentThread()
            # THREAD_PRIORITY_BELOW_NORMAL = -1, THREAD_PRIORITY_NORMAL = 0
            previous = kernel32.SetThreadPriority(handle, -1)
            if previous:
                return lambda: kernel32.SetThreadPriority(handle, previous)
            return None
        # POSIX: nice доступен без привилегий (только повышение nice).
        tid = threading.get_native_id()
        try:
            previous = os.getpriority(os.PRIO_PROCESS, tid)
        except (AttributeError, OSError):
            previous = 0
        target = max(previous, 10)
        os.setpriority(os.PRIO_PROCESS, tid, target)
        return lambda: os.setpriority(os.PRIO_PROCESS, tid, previous)
    except Exception:  # noqa: BLE001 — приоритет не критичен для работы
        return None


__all__ = ["lower_current_thread_priority"]
