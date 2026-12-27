"""Векторный индекс.

Основной путь — FAISS (IndexFlatIP по нормализованным векторам = косинусная
близость). Если faiss не установлен, используется эквивалентный перебор на
numpy — для корпуса из десятков чанков этого достаточно.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

import numpy as np


class VectorStore:
    """Хранилище векторов с поиском ближайших соседей."""

    def __init__(self, vectors: np.ndarray):
        self.vectors = np.asarray(vectors, dtype="float32")
        if self.vectors.ndim != 2:
            raise ValueError("ожидалась матрица (n_chunks, dim)")
        self._faiss = None
        try:
            import faiss

            self._faiss = faiss.IndexFlatIP(self.vectors.shape[1])
            self._faiss.add(self.vectors)
        except Exception:
            # faiss недоступен — молча падаем на numpy-перебор
            self._faiss = None

    def search(self, query_vec: np.ndarray, k: int) -> List[Tuple[int, float]]:
        """Вернуть до ``k`` пар ``(индекс_чанка, косинусная_близость)``."""
        q = np.asarray(query_vec, dtype="float32").reshape(1, -1)
        if self._faiss is not None:
            scores, idxs = self._faiss.search(q, k)
            return [
                (int(i), float(s))
                for i, s in zip(idxs[0], scores[0])
                if i != -1
            ]
        sims = self.vectors @ q[0]
        order = np.argsort(-sims)[:k]
        return [(int(i), float(sims[i])) for i in order]


def save_vectors(path: Path, vectors: np.ndarray) -> None:
    """Сохранить матрицу векторов в .npy."""
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, np.asarray(vectors, dtype="float32"))


def load_vectors(path: Path) -> np.ndarray:
    """Загрузить матрицу векторов из .npy."""
    return np.load(path)
