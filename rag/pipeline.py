"""RagPipeline — единая точка входа: сборка индекса и поиск.

Индекс строит и держит именно этот слой (также используется AI Worker).
FastAPI не ходит в индекс напрямую, а получает результаты воркера.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from .chunking import Chunk, build_chunks
from .config import RagConfig
from .hybrid import rrf_fuse

# Функция прогресса: (доля 0..1, текст сообщения).
ProgressFn = Callable[[float, str], None]


@dataclass
class SearchResult:
    """Один результат поиска."""

    chunk: Chunk
    score: float
    stage: str  # 'hybrid' (слияние BM25+вектор) или 'rerank' (после cross-encoder)


class RagPipeline:
    """Конвейер: построение индекса, загрузка с диска и гибридный поиск."""

    def __init__(self, config: RagConfig):
        self.config = config
        self.chunks: List[Chunk] = []
        self._embedder = None
        self._vstore = None
        self._bm25 = None
        self._reranker = None

    # --- ленивые тяжёлые ресурсы ---
    @property
    def embedder(self):
        if self._embedder is None:
            from .embeddings import Embedder

            self._embedder = Embedder(self.config)
        return self._embedder

    @property
    def reranker(self):
        if self._reranker is None:
            from .reranker import Reranker

            self._reranker = Reranker(self.config)
        return self._reranker

    def _build_bm25(self) -> None:
        from .bm25_index import BM25Index

        self._bm25 = BM25Index([c.text for c in self.chunks])

    # --- сборка и персистенция ---
    def build(self, progress: Optional[ProgressFn] = None) -> int:
        """Построить индекс из каталога знаний и сохранить его.

        Args:
            progress: необязательный колбэк ``(доля 0..1, сообщение)``.

        Returns:
            Число проиндексированных чанков.
        """
        def report(frac: float, msg: str) -> None:
            if progress is not None:
                progress(max(0.0, min(1.0, frac)), msg)

        report(0.02, "Читаю корпус знаний…")
        self.chunks = build_chunks(self.config)
        if not self.chunks:
            raise RuntimeError(
                f"корпус пуст: нет markdown-файлов в {self.config.knowledge_dir}"
            )

        report(0.08, f"Найдено чанков: {len(self.chunks)}. Считаю эмбеддинги…")

        def on_batch(done: int, total: int) -> None:
            # 0.08..0.88 — эмбеддинги
            frac = 0.08 + 0.80 * (done / max(total, 1))
            report(frac, f"Эмбеддинги: {done}/{total}")

        vectors = self.embedder.embed_passages(
            [c.text for c in self.chunks],
            batch_size=32,
            progress=on_batch,
        )
        from .vector_store import VectorStore

        report(0.90, "Собираю векторный и BM25 индексы…")
        self._vstore = VectorStore(vectors)
        self._build_bm25()
        report(0.95, "Сохраняю индекс на диск…")
        self.save(vectors)
        report(1.0, f"Индекс собран: чанков = {len(self.chunks)}")
        return len(self.chunks)

    def save(self, vectors) -> None:
        """Сохранить чанки (JSONL) и векторы (.npy) атомарно под файловым локом."""
        cfg = self.config
        from .index_lock import index_lock

        with index_lock(cfg.index_dir):
            cfg.index_dir.mkdir(parents=True, exist_ok=True)
            tmp_chunks = cfg.chunks_path.with_suffix(".jsonl.tmp")
            with tmp_chunks.open("w", encoding="utf-8") as fh:
                for c in self.chunks:
                    fh.write(json.dumps(c.to_dict(), ensure_ascii=False) + "\n")
            tmp_vectors = cfg.vectors_path.with_suffix(".npy.tmp")
            # numpy сам добавит .npy, если расширение не .npy — поэтому пишем
            # через файловый объект и подменяем оба файла после успешной записи.
            with tmp_vectors.open("wb") as fh:
                import numpy as np

                np.save(fh, np.asarray(vectors, dtype="float32"))
            os.replace(tmp_chunks, cfg.chunks_path)
            os.replace(tmp_vectors, cfg.vectors_path)

    def load(self) -> int:
        """Загрузить индекс с диска. Возвращает число чанков."""
        cfg = self.config
        from .index_lock import index_lock

        with index_lock(cfg.index_dir):
            if not cfg.chunks_path.exists():
                raise FileNotFoundError(
                    f"индекс не найден: {cfg.chunks_path}. Сначала соберите индекс в разделе «Плагины»."
                )
            self.chunks = []
            with cfg.chunks_path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        self.chunks.append(Chunk.from_dict(json.loads(line)))
            from .vector_store import VectorStore, load_vectors

            self._vstore = VectorStore(load_vectors(cfg.vectors_path))
        self._build_bm25()
        return len(self.chunks)

    # --- поиск ---
    def search(
        self, query: str, *, rerank: bool = True, top_k: Optional[int] = None
    ) -> List[SearchResult]:
        """Гибридный поиск; при ``rerank=True`` — с реранкингом cross-encoder'ом."""
        if not self.chunks:
            self.load()
        cfg = self.config
        top_k = top_k or cfg.final_top_k

        # 1) кандидаты от BM25 и от вектора
        bm25_hits = self._bm25.search(query, cfg.bm25_top_k)
        qvec = self.embedder.embed_query(query)
        vec_hits = self._vstore.search(qvec, cfg.vector_top_k)

        # 2) гибридное слияние через RRF
        fused = rrf_fuse([bm25_hits, vec_hits], k=cfg.rrf_k)

        if not rerank:
            return [SearchResult(self.chunks[i], s, "hybrid") for i, s in fused[:top_k]]

        # 3) реранкинг ~10 кандидатов → top-k
        cand = fused[: cfg.rerank_candidates]
        pairs = [(i, self.chunks[i].text) for i, _ in cand]
        reranked = self.reranker.rerank(query, pairs)
        return [
            SearchResult(self.chunks[i], s, "rerank") for i, s in reranked[:top_k]
        ]

    def index_meta(self) -> dict:
        """Краткая информация об индексе для интерфейса."""
        cfg = self.config
        return {
            "index_dir": str(cfg.index_dir),
            "knowledge_dir": str(cfg.knowledge_dir),
            "chunks_exists": cfg.chunks_path.exists(),
            "vectors_exists": cfg.vectors_path.exists(),
            "chunks_mtime": (
                cfg.chunks_path.stat().st_mtime if cfg.chunks_path.exists() else None
            ),
        }
