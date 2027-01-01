"""Ограничение CPU-потоков моделей RAG (torch / OpenMP / BLAS).

Тяжёлые модели (e5, cross-encoder) по умолчанию пытаются занять все ядра,
что увеличивает задержки FastAPI и других сервисов. Настройка
``RAG_CPU_THREADS`` задаёт число потоков явно (0 — авто: половина ядер,
не больше 4).
"""

from __future__ import annotations

import os
from typing import Optional

from app_config import get_settings_store

DEFAULT_RAG_CPU_THREADS = 2

_ENV_KEYS = (
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
)


def resolve_model_threads(value: Optional[int] = None) -> int:
    """Определить число потоков моделей по настройке RAG_CPU_THREADS."""
    if value is None:
        value = get_settings_store().get_int(
            "RAG_CPU_THREADS", DEFAULT_RAG_CPU_THREADS
        )
    try:
        threads = int(value or 0)
    except (TypeError, ValueError):
        threads = DEFAULT_RAG_CPU_THREADS
    if threads > 0:
        return threads
    # 0 — авто: половина доступных ядер, но не меньше 1 и не больше 4.
    return max(1, min(4, (os.cpu_count() or 2) // 2))


def configure_model_threads(
    threads: Optional[int] = None, *, import_torch: bool = True
) -> int:
    """Выставить лимит потоков для torch/OpenMP/BLAS; вернуть итоговое число.

    ``import_torch=False`` только выставляет env-переменные (быстрый старт
    фоновых процессов): сам torch загрузится позже при импорте моделей, а
    ``torch.set_num_threads`` вызовется в ``Embedder``/``Reranker``.
    """
    count = resolve_model_threads(threads)
    for key in _ENV_KEYS:
        os.environ[key] = str(count)
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    if import_torch:
        try:
            import torch  # type: ignore

            torch.set_num_threads(count)
            try:
                torch.set_num_interop_threads(max(1, min(2, count)))
            except Exception:  # noqa: BLE001 — уже инициализировано пулом
                pass
        except Exception:  # noqa: BLE001 — torch может отсутствовать
            pass
    return count


__all__ = [
    "DEFAULT_RAG_CPU_THREADS",
    "configure_model_threads",
    "resolve_model_threads",
]
