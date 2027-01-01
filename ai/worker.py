"""AI Worker — точка входа CLI (``--once`` / ``--loop``).

Логика вынесена в прикладной слой:

- ``application.incident_queue`` — claim/requeue/heartbeat очереди;
- ``application.incident_processor`` — разбор инцидента (агент, fencing, анализ);
- ``application.debounced_reindexer`` — отложенная переиндексация RAG;
- ``application.worker_runner`` — режимы ``run_once`` / ``run_loop``.

Здесь остаются CLI и совместимые имена, которые импортируют тесты/скрипты.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from ai.config import AiConfig
from application.debounced_reindexer import DebouncedReindexer
from application.incident_processor import (
    WORKER_ID,
    IncidentProcessor,
    process_incident,
)
from application.incident_queue import IncidentQueue
from application.worker_runner import run_loop, run_once
from ai.tools import discover_tools
from observability import init_sentry


async def claim_next_incident(worker_id: str) -> int | None:
    """Совместимая обёртка: атомарно забрать следующий ``pending``-инцидент."""
    return await IncidentQueue().claim_next(worker_id)


async def requeue_stale_incidents(lease_seconds: int, max_attempts: int) -> int:
    """Совместимая обёртка: вернуть в очередь/закрыть зависшие инциденты."""
    return await IncidentQueue().requeue_stale(lease_seconds, max_attempts)


def main(argv: list[str] | None = None) -> int:
    """Точка входа CLI воркера (``--once`` / ``--loop``)."""
    parser = argparse.ArgumentParser(
        description="AI Worker: разбор очереди инцидентов"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="обработать все pending-инциденты и выйти (по умолчанию)",
    )
    parser.add_argument(
        "--loop", action="store_true", help="работать постоянно (polling)"
    )
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    # Sentry включается только если задан SENTRY_DSN (иначе no-op)
    init_sentry("ai_worker")
    # Ограничиваем CPU-потоки моделей RAG в процессе воркера (RAG_CPU_THREADS).
    from rag.runtime import configure_model_threads

    configure_model_threads(import_torch=False)
    discover_tools(force=True)

    config = AiConfig()
    if args.loop:
        try:
            asyncio.run(run_loop(config))
        except KeyboardInterrupt:
            pass
        return 0
    asyncio.run(run_once(config))
    return 0


__all__ = [
    "DebouncedReindexer",
    "IncidentProcessor",
    "WORKER_ID",
    "claim_next_incident",
    "main",
    "process_incident",
    "requeue_stale_incidents",
    "run_loop",
    "run_once",
]


if __name__ == "__main__":
    raise SystemExit(main())
