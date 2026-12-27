"""BM25-индекс.

Ловит точные совпадения, которые «плывут» в векторном поиске: коды ошибок,
ID, имена хостов, стектрейсы. Токенизация простая — по словам из букв/цифр,
с приведением к нижнему регистру.
"""

from __future__ import annotations

import re
from typing import List, Sequence, Tuple

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def tokenize(text: str) -> List[str]:
    """Разбить текст на токены (буквы/цифры/подчёркивание, нижний регистр)."""
    return [t.lower() for t in _TOKEN_RE.findall(text)]


class BM25Index:
    """Обёртка над rank_bm25.BM25Okapi."""

    def __init__(self, texts: Sequence[str]):
        from rank_bm25 import BM25Okapi

        self._corpus_tokens = [tokenize(t) for t in texts]
        self._bm25 = BM25Okapi(self._corpus_tokens)

    def search(self, query: str, k: int) -> List[Tuple[int, float]]:
        """Вернуть до ``k`` пар ``(индекс_чанка, BM25-оценка)`` с оценкой > 0."""
        scores = self._bm25.get_scores(tokenize(query))
        order = sorted(range(len(scores)), key=lambda i: -scores[i])[:k]
        return [(int(i), float(scores[i])) for i in order if scores[i] > 0]
