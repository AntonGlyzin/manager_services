"""Режимы работы AI Worker: разовый проход по очереди и цикл-демон."""

from __future__ import annotations

import asyncio
import time

from sqlalchemy.exc import OperationalError

from ai.config import AiConfig
from ai.llm import LlmClient, probe_llm
from ai.tools import discover_tools
from app_config import ensure_env_file
from db.session import init_db

from .debounced_reindexer import DebouncedReindexer
from .incident_processor import WORKER_ID, IncidentProcessor
from .incident_queue import IncidentQueue


def _load_rag():
    """Загрузить RAG-индекс (через кэш, сам перечитывает индекс по mtime)."""
    try:
        from rag.cache import get_pipeline
        from rag.config import RagConfig

        return get_pipeline(RagConfig())
    except Exception as exc:  # noqa: BLE001
        print(f"[ai_worker] RAG недоступен: {exc}")
        return None


async def run_once(config: AiConfig, *, drain: bool = True) -> int:
    """Обработать готовые pending-инциденты: drain=True — все, иначе один."""
    ensure_env_file()
    discover_tools(force=True)
    await init_db()
    queue = IncidentQueue()
    await queue.requeue_stale(config.lease_seconds, config.max_attempts)
    retried = await queue.requeue_failed_llm(include_rejected=True)
    if retried:
        print(f"[ai_worker] возвращено в очередь failed-инцидентов после ошибок LLM: {retried}")
    llm = LlmClient(config)
    reindexer = DebouncedReindexer(config.knowledge_debounce_seconds)
    on_knowledge = reindexer.mark_dirty if config.auto_reindex_after_incident else None
    processor = IncidentProcessor(llm, config, rag=None, worker_id=WORKER_ID)
    processed = 0
    while True:
        incident_id = await queue.claim_next(WORKER_ID)
        if incident_id is None:
            break
        # индекс перечитывается по mtime — переиндексация подхватывается без рестарта
        rag = await asyncio.to_thread(_load_rag)
        processor.rag = rag
        await processor.process(incident_id, on_knowledge_saved=on_knowledge)
        processed += 1
        if not drain:
            break
    if config.auto_reindex_after_incident:
        await reindexer.flush()
    if processed == 0:
        print("[ai_worker] pending-инцидентов нет")
    return processed


async def run_loop(config: AiConfig) -> None:
    """Режим демона: опрашивать очередь и разбирать новые инциденты."""
    ensure_env_file()
    discover_tools(force=True)
    await init_db()
    queue = IncidentQueue()
    await queue.requeue_stale(config.lease_seconds, config.max_attempts)
    # Перезапуск воркера — это в т.ч. применение новых настроек LLM/ключа:
    # даём failed-инцидентам с ошибками LLM (включая 400/401/403) шанс снова
    # попасть в очередь уже с новой конфигурацией.
    retried = await queue.requeue_failed_llm(include_rejected=True)
    if retried:
        print(f"[ai_worker] возвращено в очередь failed-инцидентов после ошибок LLM: {retried}")
    llm = LlmClient(config)  # один клиент и общий circuit breaker на процесс
    reindexer = DebouncedReindexer(config.knowledge_debounce_seconds)
    on_knowledge = reindexer.mark_dirty if config.auto_reindex_after_incident else None
    if config.auto_reindex_after_incident:
        reindexer.start()
    print(
        f"[ai_worker] запущен; worker={WORKER_ID}; опрос каждые "
        f"{config.poll_interval} с; провайдер={config.llm_provider}; "
        f"LLM={config.llm_base_url}; модель={config.llm_model}"
    )
    last_requeue = time.monotonic()
    last_llm_recovery = time.monotonic()
    llm_recovery_interval = max(30.0, float(config.retry_backoff_seconds) * 6.0)
    try:
        while True:
            try:
                now = time.monotonic()
                if now - last_requeue >= max(30.0, float(config.lease_seconds)):
                    try:
                        await queue.requeue_stale(
                            config.lease_seconds, config.max_attempts
                        )
                    except Exception as exc:  # noqa: BLE001
                        print(f"[ai_worker] requeue stale failed: {exc}")
                    last_requeue = now

                # Если LLM снова доступна (например, поднялся llama-server),
                # возвращаем failed-инциденты с временными ошибками LLM.
                if now - last_llm_recovery >= llm_recovery_interval:
                    last_llm_recovery = now
                    try:
                        if await asyncio.to_thread(probe_llm, config, 2.0):
                            requeued = await queue.requeue_failed_llm(
                                include_rejected=False
                            )
                            if requeued:
                                print(
                                    "[ai_worker] LLM доступна — возвращено в очередь "
                                    f"failed-инцидентов: {requeued}"
                                )
                    except Exception as exc:  # noqa: BLE001
                        print(f"[ai_worker] проверка доступности LLM failed: {exc}")

                incident_id = await queue.claim_next(WORKER_ID)
                if incident_id is None:
                    await asyncio.sleep(config.poll_interval)
                    continue
                rag = await asyncio.to_thread(_load_rag)
                processor = IncidentProcessor(
                    llm, config, rag=rag, worker_id=WORKER_ID
                )
                ok = await processor.process(
                    incident_id, on_knowledge_saved=on_knowledge
                )
                if ok:
                    # Успешный разбор — признак, что LLM работает; можно
                    # повторить инциденты, упавшие по её недоступности.
                    requeued = await queue.requeue_failed_llm(
                        include_rejected=False
                    )
                    if requeued:
                        print(
                            "[ai_worker] LLM работает — возвращено в очередь "
                            f"failed-инцидентов: {requeued}"
                        )
            except OperationalError as exc:
                # SQLite может кратковременно вернуть «database is locked»
                # (например, во время миграции/другого писателя) — не роняем воркер.
                message = str(exc).lower()
                if "locked" in message or "busy" in message:
                    print(
                        f"[ai_worker] БД занята ({exc}); повтор через "
                        f"{max(1.0, float(config.poll_interval)):.0f} с"
                    )
                    await asyncio.sleep(max(1.0, float(config.poll_interval)))
                    continue
                raise
    finally:
        await reindexer.stop()
        if config.auto_reindex_after_incident:
            await reindexer.flush()
