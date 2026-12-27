"""Конфигурация RAG-конвейера (Неделя 2).

Все параметры можно переопределить переменными окружения — так удобно
сравнивать варианты (например, включать/выключать реранкинг или менять
модель) без правки кода.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Корень проекта: .../manager_services (rag/ лежит на уровень ниже)
ROOT = Path(__file__).resolve().parent.parent


def _env_path(name: str, default: Path) -> Path:
    val = os.environ.get(name)
    return Path(val) if val else default


@dataclass
class RagConfig:
    """Настройки конвейера. Значения по умолчанию — из архитектурного решения."""

    # --- где лежит корпус знаний и куда кладём собранный индекс ---
    knowledge_dir: Path = field(
        default_factory=lambda: _env_path("RAG_KNOWLEDGE_DIR", ROOT / "knowledge")
    )
    index_dir: Path = field(
        default_factory=lambda: _env_path("RAG_INDEX_DIR", ROOT / "data" / "index")
    )

    # --- чанкинг (п.6: размер ~400 символов, перекрытие ~80) ---
    chunk_size: int = int(os.environ.get("RAG_CHUNK_SIZE", "400"))
    chunk_overlap: int = int(os.environ.get("RAG_CHUNK_OVERLAP", "80"))

    # --- модели ---
    # локальная мультиязычная модель эмбеддингов; для e5 обязательны префиксы
    embed_model: str = os.environ.get(
        "RAG_EMBED_MODEL", "intfloat/multilingual-e5-small"
    )
    # cross-encoder для реранкинга вторым этапом (мультиязычный)
    rerank_model: str = os.environ.get(
        "RAG_RERANK_MODEL", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    )
    device: str = os.environ.get("RAG_DEVICE", "cpu")

    # --- поиск ---
    bm25_top_k: int = int(os.environ.get("RAG_BM25_TOPK", "10"))
    vector_top_k: int = int(os.environ.get("RAG_VECTOR_TOPK", "10"))
    rerank_candidates: int = int(os.environ.get("RAG_RERANK_CANDIDATES", "10"))
    final_top_k: int = int(os.environ.get("RAG_FINAL_TOPK", "3"))
    # константа Reciprocal Rank Fusion (стандартное значение из литературы)
    rrf_k: int = int(os.environ.get("RAG_RRF_K", "60"))

    @property
    def chunks_path(self) -> Path:
        """Файл с чанками (JSONL)."""
        return self.index_dir / "chunks.jsonl"

    @property
    def vectors_path(self) -> Path:
        """Файл с матрицей векторов (numpy .npy)."""
        return self.index_dir / "vectors.npy"
