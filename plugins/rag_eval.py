"""Плагин: оценка качества RAG на golden set."""

from __future__ import annotations

from typing import Any, Dict

from plugins.base import Plugin, PluginContext, PluginParam


def _format_metrics(result: Dict) -> Dict:
    """Привести метрики к JSON-виду (ключи hit@k — строками)."""
    return {
        "n": result["n"],
        "hit@1": round(result["hit@k"][1], 4),
        "hit@3": round(result["hit@k"][3], 4),
        "hit@5": round(result["hit@k"][5], 4),
        "mrr": round(result["mrr"], 4),
        "misses": result["misses"],
    }


class RagEvalPlugin(Plugin):
    """Сравнение «гибрид» vs «гибрид + реранкинг» на golden set."""

    name = "rag_eval"
    title = "Оценка на golden set"
    execution = "process"
    description = (
        "Сравнивает гибридный поиск и гибридный поиск с реранкингом на "
        "data/golden_set.json: hit@1/3/5, MRR и список промахов."
    )
    category = "rag"
    params = [
        PluginParam(
            name="use_rerank",
            label="Сравнивать с реранкингом",
            type="bool",
            default=True,
            help="Если выключить — оценивается только гибридный поиск",
        ),
    ]

    def run(self, ctx: PluginContext, params: Dict[str, Any], progress) -> dict:
        from rag.cache import get_pipeline
        from rag.config import RagConfig
        from rag.evaluate import evaluate, load_golden_set

        golden_path = ctx.data_dir / "golden_set.json"
        progress(2.0, "Загружаю golden set и индекс…")
        golden = load_golden_set(golden_path)
        pipeline = get_pipeline(RagConfig())
        use_rerank = bool(params.get("use_rerank", True))

        # Прогреваем модели заранее: загрузка идёт с local_files_only и
        # занимает секунды, но пользователь видит, что задача не «стоит».
        progress(3.0, "Загружаю модель эмбеддингов…")
        _ = pipeline.embedder
        if use_rerank:
            progress(4.0, "Загружаю модель реранкера…")
            _ = pipeline.reranker

        without = evaluate(
            pipeline,
            golden,
            rerank=False,
            progress=progress,
            progress_span=(5.0, 35.0),
        )
        result: Dict[str, Any] = {
            "golden_set": str(golden_path),
            "n": len(golden),
            "without_rerank": _format_metrics(without),
        }
        if use_rerank:
            with_rr = evaluate(
                pipeline,
                golden,
                rerank=True,
                progress=progress,
                progress_span=(40.0, 95.0),
            )
            result["with_rerank"] = _format_metrics(with_rr)
        progress(100.0, "Оценка завершена")
        return result
