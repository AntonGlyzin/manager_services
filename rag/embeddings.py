"""Эмбеддинги через sentence-transformers.

Для моделей семейства e5 (например, intfloat/multilingual-e5-small) обязательны
префиксы ``query:`` / ``passage:`` — без них качество заметно падает. Префиксы
добавляются автоматически, если в имени модели есть ``e5``.
"""

from __future__ import annotations

from typing import Sequence

import numpy as np

from .config import RagConfig


class Embedder:
    """Обёртка над SentenceTransformer с корректными префиксами."""

    def __init__(self, config: RagConfig):
        # импорт ленивый: тянет torch, ставить/грузить долго
        from sentence_transformers import SentenceTransformer

        self.config = config
        self.model = SentenceTransformer(config.embed_model, device=config.device)
        self._prefixes = "e5" in config.embed_model.lower()

    def _prefixed(self, texts: Sequence[str], prefix: str) -> list[str]:
        if self._prefixes:
            return [f"{prefix}: {t}" for t in texts]
        return list(texts)

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        """Векторы для документов корпуса (префикс ``passage:``)."""
        return self.model.encode(
            self._prefixed(texts, "passage"),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        ).astype("float32")

    def embed_query(self, text: str) -> np.ndarray:
        """Вектор для поискового запроса (префикс ``query:``)."""
        return self.model.encode(
            self._prefixed([text], "query"),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )[0].astype("float32")
