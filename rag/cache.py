"""Кэш загруженного RAG-индекса для веб-приложения и воркера.

Загрузка эмбеддера (sentence-transformers) и индекса с диска — дорогая
операция, поэтому держим один экземпляр ``RagPipeline`` на процесс.
Ключ кэша включает параметры конфигурации и mtime файлов индекса: после
переиндексации или смены настроек конвейер пересоздаётся автоматически.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

from .config import RagConfig
from .pipeline import RagPipeline

_lock = threading.Lock()
_cached: Optional[RagPipeline] = None
_cached_key: Optional[tuple] = None


def _file_sig(path: Path) -> Optional[tuple[int, int]]:
    """(mtime_ns, size) файла или None, если файла нет."""
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def config_key(config: RagConfig) -> tuple:
    """Ключ кэша: настройки, влияющие на модель/индекс."""
    return (
        str(config.knowledge_dir),
        str(config.index_dir),
        config.embed_model,
        config.rerank_model,
        config.device,
        config.chunk_size,
        config.chunk_overlap,
        config.bm25_top_k,
        config.vector_top_k,
        config.rerank_candidates,
        config.final_top_k,
        config.rrf_k,
        _file_sig(config.chunks_path),
        _file_sig(config.vectors_path),
    )


def get_pipeline(config: Optional[RagConfig] = None) -> RagPipeline:
    """Вернуть загруженный конвейер; перечитать индекс, если он изменился."""
    global _cached, _cached_key
    config = config or RagConfig()
    key = config_key(config)
    with _lock:
        if _cached is not None and _cached_key == key:
            return _cached
        pipeline = RagPipeline(config)
        pipeline.load()
        _cached = pipeline
        _cached_key = key
        return pipeline


def invalidate_cache() -> None:
    """Сбросить кэш (например, после сохранения настроек RAG)."""
    global _cached, _cached_key
    with _lock:
        _cached = None
        _cached_key = None
