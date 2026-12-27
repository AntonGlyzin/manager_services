"""Гибридное слияние ранжирований через Reciprocal Rank Fusion (RRF).

BM25 и косинусная близость имеют разные шкалы, поэтому складывать их оценки
напрямую нельзя. RRF объединяет по *позиции* в ранжировании, а не по величине
оценки — это устойчиво и не требует нормализации.
"""

from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple


def rrf_fuse(
    rankings: Iterable[Sequence[Tuple[int, float]]], k: int = 60
) -> List[Tuple[int, float]]:
    """Слить несколько ранжирований (списки ``(idx, score)`` по убыванию) в одно.

    Для каждого документа складываем ``1 / (k + rank + 1)`` по всем
    ранжированиям, где он встретился. Результат — список ``(idx, score)``
    по убыванию итоговой оценки.
    """
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, (idx, _score) in enumerate(ranking):
            scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores.items(), key=lambda kv: -kv[1])
