"""Плагин: построить (пересобрать) RAG-индекс из каталога knowledge/."""

from __future__ import annotations

import time
from typing import Any, Dict

from plugins.base import Plugin, PluginContext


class RagIndexPlugin(Plugin):
    """Пересобирает индекс (чанки → эмбеддинги → сохранение) и перезапускает воркер."""

    name = "rag_index"
    title = "Переиндексировать RAG"
    execution = "process"
    invalidate_rag_after = True
    restart_worker_after = True
    description = (
        "Собирает чанки из всех markdown-файлов knowledge/ (включая "
        "knowledge/<service>/), считает эмбеддинги, сохраняет индекс и "
        "автоматически перезапускает AI Worker."
    )
    category = "rag"
    params = []

    def run(self, ctx: PluginContext, params: Dict[str, Any], progress) -> dict:
        from rag.cache import invalidate_cache
        from rag.config import RagConfig
        from rag.pipeline import RagPipeline

        started = time.monotonic()
        progress(1.0, "Готовлю RAG-конвейер…")
        config = RagConfig()
        pipeline = RagPipeline(config)

        def on_build(frac: float, message: str) -> None:
            progress(2.0 + frac * 86.0, message)

        chunks = pipeline.build(progress=on_build)
        invalidate_cache()
        progress(90.0, "Индекс сохранён. Перезапускаю AI Worker…")
        restart = ctx.restart_ai_worker()
        progress(100.0, f"Готово: чанков = {chunks}")
        return {
            "chunks": chunks,
            "index_dir": str(config.index_dir),
            "knowledge_dir": str(config.knowledge_dir),
            "embed_model": config.embed_model,
            "rerank_model": config.rerank_model,
            "restart_worker": restart,
            "duration_s": round(time.monotonic() - started, 2),
        }
