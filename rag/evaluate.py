"""Оценка качества поиска на golden set.

Метрики: hit rate @ k (доля запросов, у которых релевантный чанк попал в top-k)
и MRR (средний обратный ранг первого релевантного результата). Сравниваем
«до» (только гибрид) и «после» (гибрид + реранкинг).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from .pipeline import RagPipeline

ProgressFn = Callable[[float, str], None]


def load_golden_set(path: Path) -> List[dict]:
    """Загрузить golden set: список ``{"query": ..., "relevant": [ref, ...]}``."""
    with Path(path).open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _matches(chunk_id: str, relevant: Sequence[str]) -> bool:
    """Чанк релевантен, если его id совпадает с ref или начинается с ``ref-``."""
    return any(chunk_id == ref or chunk_id.startswith(ref + "-") for ref in relevant)


def evaluate(
    pipeline: RagPipeline,
    golden: Sequence[dict],
    *,
    rerank: bool,
    k_values: Sequence[int] = (1, 3, 5),
    progress: Optional[ProgressFn] = None,
    progress_span: tuple[float, float] = (0.0, 1.0),
) -> Dict:
    """Посчитать hit rate @ k и MRR для одного режима поиска."""
    max_k = max(k_values)
    hits = {k: 0 for k in k_values}
    rr = 0.0
    misses: List[str] = []
    total = max(len(golden), 1)
    lo, hi = progress_span

    for index, item in enumerate(golden):
        results = pipeline.search(item["query"], rerank=rerank, top_k=max_k)
        rank = None
        for i, res in enumerate(results):
            if _matches(res.chunk.id, item["relevant"]):
                rank = i + 1
                break
        if rank is None:
            misses.append(item["query"])
        for k in k_values:
            if rank is not None and rank <= k:
                hits[k] += 1
        rr += (1.0 / rank) if rank else 0.0
        if progress is not None:
            frac = lo + (hi - lo) * ((index + 1) / total)
            mode = "с реранкингом" if rerank else "гибрид"
            progress(frac, f"Оценка ({mode}): {index + 1}/{len(golden)}")
        # Отдаём GIL/квант времени event loop веб-консоли: оценка не должна
        # приводить к таймаутам heartbeat/логов других сервисов.
        time.sleep(0.01)

    n = max(len(golden), 1)
    return {
        "n": len(golden),
        "hit@k": {k: hits[k] / n for k in k_values},
        "mrr": rr / n,
        "misses": misses,
    }
