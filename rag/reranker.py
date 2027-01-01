"""Реранкинг вторым этапом: cross-encoder пересортировывает кандидатов.

Гибридный поиск отдаёт ~10 кандидатов; cross-encoder оценивает пару
``(запрос, чанк)`` целиком и точно пересортировывает их в top-k. Это дороже
би-энкодера, поэтому применяем только к небольшому числу кандидатов.
"""

from __future__ import annotations

from typing import List, Sequence, Tuple

from .config import RagConfig


class Reranker:
    """Обёртка над sentence_transformers.CrossEncoder."""

    def __init__(self, config: RagConfig):
        from .runtime import configure_model_threads

        configure_model_threads()
        from sentence_transformers import CrossEncoder

        self.config = config
        # Сначала локальный кэш, чтобы не ждать сетевых ретраев HF Hub.
        try:
            self.model = CrossEncoder(
                config.rerank_model, device=config.device, local_files_only=True
            )
        except Exception:  # noqa: BLE001 — модели ещё нет в кэше, качаем
            self.model = CrossEncoder(config.rerank_model, device=config.device)

    def rerank(
        self, query: str, candidates: Sequence[Tuple[int, str]]
    ) -> List[Tuple[int, float]]:
        """Пересортировать ``(idx, text)`` по релевантности запросу."""
        if not candidates:
            return []
        pairs = [(query, text) for _idx, text in candidates]
        scores = self.model.predict(pairs)
        ranked = sorted(
            (
                (idx, float(score))
                for (idx, _text), score in zip(candidates, scores)
            ),
            key=lambda kv: -kv[1],
        )
        return ranked
