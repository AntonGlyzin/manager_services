"""Сборка контекста выполнения плагинов (пути, кэш RAG, перезапуск воркера)."""

from __future__ import annotations

from app_config import ROOT
from plugins import PluginContext
from rag.cache import invalidate_cache
from rag.config import RagConfig


def build_plugin_context(process_manager) -> PluginContext:
    """Контекст плагина с актуальными настройками RAG и менеджером процессов."""
    rag_config = RagConfig()
    restart = (
        (lambda: process_manager.restart_ai_worker())
        if process_manager is not None
        else None
    )
    return PluginContext(
        root=ROOT,
        knowledge_dir=rag_config.knowledge_dir,
        data_dir=ROOT / "data",
        invalidate_rag=invalidate_cache,
        restart_worker=restart,
    )
