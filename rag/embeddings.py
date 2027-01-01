"""Эмбеддинги через sentence-transformers.

Для моделей семейства e5 (например, intfloat/multilingual-e5-small) обязательны
префиксы ``query:`` / ``passage:`` — без них качество заметно падает. Префиксы
добавляются автоматически, если в имени модели есть ``e5``.
"""

from __future__ import annotations

from typing import Callable, Optional, Sequence

import numpy as np

from .config import RagConfig

ProgressCallback = Callable[[int, str], None]


class Embedder:
    """Обёртка над SentenceTransformer с корректными префиксами."""

    def __init__(self, config: RagConfig):
        # импорт ленивый: тянет torch, ставить/грузить долго
        from .runtime import configure_model_threads

        configure_model_threads()
        from sentence_transformers import SentenceTransformer

        self.config = config
        # Сначала пробуем локальный кэш: иначе huggingface_hub на каждый
        # запуск ходит в сеть за метаданными и при 429/offline зависает на
        # ретраях, хотя модель уже скачана.
        try:
            self.model = SentenceTransformer(
                config.embed_model, device=config.device, local_files_only=True
            )
        except Exception:  # noqa: BLE001 — модели ещё нет в кэше, качаем
            self.model = SentenceTransformer(config.embed_model, device=config.device)
        self._prefixes = "e5" in config.embed_model.lower()

    def _prefixed(self, texts: Sequence[str], prefix: str) -> list[str]:
        if self._prefixes:
            return [f"{prefix}: {t}" for t in texts]
        return list(texts)

    def embed_passages(
        self,
        texts: Sequence[str],
        *,
        batch_size: int = 32,
        progress: Optional[ProgressCallback] = None,
    ) -> np.ndarray:
        """Векторы для документов корпуса (префикс ``passage:``).

        Кодируем батчами, чтобы можно было показывать прогресс индексации.
        """
        items = self._prefixed(texts, "passage")
        if not items:
            return np.zeros((0, 0), dtype="float32")
        parts = []
        total = len(items)
        step = max(1, int(batch_size))
        for start in range(0, total, step):
            chunk = items[start:start + step]
            parts.append(
                self.model.encode(
                    chunk,
                    normalize_embeddings=True,
                    convert_to_numpy=True,
                    show_progress_bar=False,
                ).astype("float32")
            )
            if progress is not None:
                done = min(start + len(chunk), total)
                progress(done, total)
        return np.vstack(parts).astype("float32")

    def embed_query(self, text: str) -> np.ndarray:
        """Вектор для поискового запроса (префикс ``query:``)."""
        return self.model.encode(
            self._prefixed([text], "query"),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )[0].astype("float32")
