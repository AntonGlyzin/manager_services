"""Конфигурация RAG-конвейера.

Все параметры читаются через ``SettingsStore`` (``.env`` загружается
``app_config``) — так удобно менять модели и параметры поиска из
веб-интерфейса без правки кода. Значения вычисляются при создании
``RagConfig()``, поэтому после сохранения настроек новые экземпляры сразу
видят изменения.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app_config import get_settings_store
from app_paths import APP_DIR, resolve_app_path

ROOT = APP_DIR
settings = get_settings_store()


def _path(key: str, default: Path) -> Path:
    """Путь из настройки (относительный — от APP_DIR) с безопасным фолбэком.

    Если в ``.env`` остался абсолютный путь со старой машины/недоступный
    каталог (например, ``C:\\Users\\other\\...``), используем локальный
    каталог по умолчанию, а не падаем с PermissionError.
    """
    raw = settings.get(key, "")
    fallback = resolve_app_path(default)
    if not raw:
        return fallback
    candidate = resolve_app_path(raw)
    try:
        if candidate.is_dir():
            return candidate
        parent_ok = candidate.parent.is_dir()
    except OSError:
        parent_ok = False
    if parent_ok:
        # каталог ещё не создан, но родитель доступен (относительный/рабочий путь)
        return candidate
    # старый абсолютный путь с другой машины/профиля (PermissionError) —
    # локальный путь по умолчанию вместо падения
    print(f"[rag] {key}={raw!r} недоступен — использую локальный путь {fallback}")
    return fallback


@dataclass
class RagConfig:
    """Настройки конвейера. Значения по умолчанию — из схемы настроек."""

    # --- где лежит корпус знаний и куда кладём собранный индекс ---
    knowledge_dir: Path = field(
        default_factory=lambda: _path("RAG_KNOWLEDGE_DIR", ROOT / "knowledge")
    )
    index_dir: Path = field(
        default_factory=lambda: _path("RAG_INDEX_DIR", ROOT / "data" / "index")
    )

    # --- чанкинг (размер ~400 символов, перекрытие ~80) ---
    chunk_size: int = field(
        default_factory=lambda: settings.get_int("RAG_CHUNK_SIZE", 400)
    )
    chunk_overlap: int = field(
        default_factory=lambda: settings.get_int("RAG_CHUNK_OVERLAP", 80)
    )

    # --- модели ---
    # локальная мультиязычная модель эмбеддингов; для e5 обязательны префиксы
    embed_model: str = field(
        default_factory=lambda: settings.get(
            "RAG_EMBED_MODEL", "intfloat/multilingual-e5-small"
        )
    )
    # cross-encoder для реранкинга вторым этапом (мультиязычный)
    rerank_model: str = field(
        default_factory=lambda: settings.get(
            "RAG_RERANK_MODEL", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
        )
    )
    device: str = field(default_factory=lambda: settings.get("RAG_DEVICE", "cpu"))

    # --- поиск ---
    bm25_top_k: int = field(
        default_factory=lambda: settings.get_int("RAG_BM25_TOPK", 10)
    )
    vector_top_k: int = field(
        default_factory=lambda: settings.get_int("RAG_VECTOR_TOPK", 10)
    )
    rerank_candidates: int = field(
        default_factory=lambda: settings.get_int("RAG_RERANK_CANDIDATES", 10)
    )
    final_top_k: int = field(
        default_factory=lambda: settings.get_int("RAG_FINAL_TOPK", 3)
    )
    # константа Reciprocal Rank Fusion (стандартное значение из литературы)
    rrf_k: int = field(default_factory=lambda: settings.get_int("RAG_RRF_K", 60))

    @property
    def chunks_path(self) -> Path:
        """Файл с чанками (JSONL)."""
        return self.index_dir / "chunks.jsonl"

    @property
    def vectors_path(self) -> Path:
        """Файл с матрицей векторов (numpy .npy)."""
        return self.index_dir / "vectors.npy"
