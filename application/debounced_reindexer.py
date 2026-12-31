"""Отложенная (debounce) переиндексация RAG после новых знаний из инцидентов."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import Optional


def rebuild_rag_index() -> int:
    """Пересобрать RAG-индекс (вызывается из отдельного потока)."""
    from rag.cache import get_pipeline, invalidate_cache
    from rag.config import RagConfig
    from rag.pipeline import RagPipeline

    config = RagConfig()
    try:
        pipeline = get_pipeline(config)
    except Exception:  # noqa: BLE001 — индекса ещё нет, собираем с нуля
        pipeline = RagPipeline(config)
    chunks = pipeline.build()
    invalidate_cache()
    return chunks


class DebouncedReindexer:
    """Коалесcинг переиндексации: не чаще раза в ``delay`` секунд.

    Инциденты только помечают «грязный» флаг; фоновая задача ждёт ``delay``
    и делает одну пересборку индекса на всю пачку, не блокируя очередь.
    """

    def __init__(self, delay: float):
        self.delay = max(1.0, float(delay))
        self._dirty = False
        self._task: Optional[asyncio.Task] = None

    def mark_dirty(self) -> None:
        self._dirty = True

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.delay)
            if not self._dirty:
                continue
            self._dirty = False
            try:
                n = await asyncio.to_thread(rebuild_rag_index)
                print(f"[ai_worker] RAG переиндексирован (debounce): чанков={n}")
            except Exception as exc:  # noqa: BLE001
                self._dirty = True
                print(f"[ai_worker] отложенная переиндексация не удалась: {exc}")

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

    async def flush(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        try:
            n = await asyncio.to_thread(rebuild_rag_index)
            print(f"[ai_worker] RAG переиндексирован: чанков={n}")
        except Exception as exc:  # noqa: BLE001
            self._dirty = True
            print(f"[ai_worker] переиндексация не удалась: {exc}")
