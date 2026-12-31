"""RAG-конвейер.

Цепочка конвейера:

    корпус знаний → чанкинг по разделам → эмбеддинги (e5, query:/passage:)
    → гибридный поиск (BM25 + вектор, слияние RRF)
    → реранкинг cross-encoder'ом → оценка на golden set (hit rate @ k).

Тяжёлые зависимости (sentence-transformers, faiss, rank_bm25) импортируются
лениво — внутри соответствующих модулей, а не здесь, чтобы импорт пакета
оставался дешёвым.
"""

from .config import RagConfig

__all__ = ["RagConfig"]
