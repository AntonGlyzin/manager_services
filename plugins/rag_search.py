"""Плагин: поиск по собранному RAG-индексу."""

from __future__ import annotations

from typing import Any, Dict

from plugins.base import Plugin, PluginContext, PluginParam


class RagSearchPlugin(Plugin):
    """Гибридный поиск (BM25 + вектор) с опциональным реранкингом."""

    name = "rag_search"
    title = "Поиск по RAG-индексу"
    execution = "process"
    description = (
        "Гибридный поиск по базе знаний (BM25 + векторное сходство, слияние RRF); "
        "при включённом реранкинге кандидаты пересортировываются cross-encoder'ом."
    )
    category = "rag"
    params = [
        PluginParam(
            name="query",
            label="Поисковый запрос",
            type="str",
            required=True,
            help="Например, 'payment gateway timeout'",
        ),
        PluginParam(
            name="top_k",
            label="Сколько результатов",
            type="int",
            default=3,
            help="1–10",
        ),
        PluginParam(
            name="rerank",
            label="Реранкинг cross-encoder'ом",
            type="bool",
            default=True,
        ),
    ]

    def run(self, ctx: PluginContext, params: Dict[str, Any], progress) -> dict:
        from rag.cache import get_pipeline
        from rag.config import RagConfig

        progress(5.0, "Загружаю индекс и модель эмбеддингов…")
        pipeline = get_pipeline(RagConfig())
        top_k = max(1, min(int(params.get("top_k") or 3), 10))
        rerank = bool(params.get("rerank"))
        progress(45.0, "Ищу релевантные чанки…")
        results = pipeline.search(str(params["query"]), rerank=rerank, top_k=top_k)
        progress(100.0, f"Найдено результатов: {len(results)}")
        return {
            "query": params["query"],
            "rerank": rerank,
            "top_k": top_k,
            "results": [
                {
                    "rank": rank,
                    "id": res.chunk.id,
                    "source": res.chunk.source,
                    "section": res.chunk.section,
                    "score": round(float(res.score), 4),
                    "stage": res.stage,
                    "text": res.chunk.text[:800],
                }
                for rank, res in enumerate(results, 1)
            ],
        }
