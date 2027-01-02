"""Прикладной сценарий разбора одного инцидента AI Worker'ом.

Оркестрирует загрузку claimed-инцидента, агентный цикл (LLM + инструменты),
fenced-фиксацию результата и запись анализа; SQL очереди — в
``IncidentRepository``, переиндексация — в ``DebouncedReindexer``.
"""

from __future__ import annotations

import asyncio
import os
import socket
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from ai.agent import run_agent
from ai.config import AiConfig
from ai.llm import ChatModel, LlmClientError, LlmUnavailable
from ai.tools import ToolContext, build_tools
from db.models import AiAnalysis
from db.repositories import IncidentRepository
from db.session import SessionLocal
from observability import capture_exception

from .incident_queue import IncidentQueue
from .knowledge import save_incident_knowledge
from .notifications import TelegramNotifier

WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"


class IncidentProcessor:
    """Разбор одного инцидента: агент → fenced-статус → ``ai_analyses``."""

    def __init__(
        self,
        llm: ChatModel,
        config: AiConfig,
        rag=None,
        *,
        worker_id: str = WORKER_ID,
        session_factory=SessionLocal,
        queue: Optional[IncidentQueue] = None,
        agent_runner=run_agent,
        tools_builder=build_tools,
        knowledge_saver=save_incident_knowledge,
        notifier=None,
    ) -> None:
        self.llm = llm
        self.config = config
        self.rag = rag
        self.worker_id = worker_id
        self._session_factory = session_factory
        self._queue = queue if queue is not None else IncidentQueue(session_factory)
        self._agent_runner = agent_runner
        self._tools_builder = tools_builder
        self._knowledge_saver = knowledge_saver
        self._notifier = notifier if notifier is not None else TelegramNotifier()

    async def _heartbeat_loop(self, incident_id: int, interval: float) -> None:
        """Продлевать lease, пока агент работает (тикает между await LLM)."""
        while True:
            await asyncio.sleep(interval)
            try:
                await self._queue.heartbeat(incident_id, self.worker_id)
            except Exception as exc:  # noqa: BLE001 — heartbeat не должен ронять обработку
                print(f"[ai_worker] heartbeat #{incident_id} error: {exc}")

    async def process(
        self,
        incident_id: int,
        *,
        on_knowledge_saved: Optional[Callable[[], None]] = None,
    ) -> bool:
        """Разобрать один инцидент. True — успех (ai_status=done).

        Финальные записи выполняются fenced-обновлением: ``UPDATE incidents ...
        WHERE id=? AND claimed_by=? AND status='analyzing'``. Если lease потерян
        (инцидент перехвачен/возвращён в очередь другим воркером), ничего не пишем.
        """
        async with self._session_factory() as session:
            repo = IncidentRepository(session)
            claimed = await repo.get_claimed(incident_id, self.worker_id)
            if claimed is None:
                return False
            incident, service = claimed
            config = self.config

            info = {
                "id": incident.id,
                "service": service.name if service else "unknown",
                "summary": incident.summary,
                "created_at": (
                    incident.created_at.isoformat() if incident.created_at else ""
                ),
            }
            ctx = ToolContext(
                session=session,
                logs_dir=config.logs_dir,
                rag=self.rag,
                allow_restart=config.allow_restart,
                incident_id=incident.id,
            )
            tools = self._tools_builder(ctx)
            attempts = int(incident.attempts or 1)

            print(
                f"[ai_worker] инцидент #{incident_id}: старт ({info['service']}, "
                f"попытка {attempts})"
            )
            heartbeat_interval = max(5.0, float(config.lease_seconds) / 3.0)
            heartbeat_task = asyncio.create_task(
                self._heartbeat_loop(incident.id, heartbeat_interval)
            )
            result = None
            error_text: str | None = None
            retryable = True
            try:
                result = await self._agent_runner(
                    info, self.llm, tools, config.max_steps
                )
                if not result.finished:
                    error_text = (
                        result.recommendation
                        or "агент не пришёл к ответу за отведённое число шагов"
                    )
                elif not result.report.strip():
                    error_text = "агент вернул пустой отчёт"
                elif not result.root_cause:
                    error_text = "в отчёте агента не найден ROOT CAUSE"
            except LlmClientError as exc:
                text = str(exc)
                error_text = (
                    text
                    if text.startswith("LLM request rejected")
                    else f"LLM request rejected: {text}"
                )
                retryable = False
            except LlmUnavailable as exc:
                error_text = f"LLM unavailable: {exc}"
            except Exception as exc:  # noqa: BLE001
                capture_exception(exc)
                error_text = f"worker error: {exc}"
            finally:
                heartbeat_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await heartbeat_task

            now = datetime.now(timezone.utc)
            if error_text is None and result is not None:
                # Fenced commit: статус меняем только если lease всё ещё наш.
                finished = await repo.fenced_update(
                    incident_id,
                    self.worker_id,
                    {
                        "status": "done",
                        "resolved_at": now,
                        "claimed_by": None,
                        "claimed_at": None,
                        "next_retry_at": None,
                        "last_error": None,
                    },
                )
                if not finished:
                    print(
                        f"[ai_worker] инцидент #{incident_id}: lease потерян — "
                        "результат не записываю"
                    )
                    return False
                analysis = AiAnalysis(
                    incident_id=incident_id,
                    ai_status="done",
                    root_cause=result.root_cause,
                    recommendation=result.recommendation,
                    tokens_used=result.tokens_used,
                    steps=result.steps,
                    error=None,
                )
                await repo.save_analysis(analysis)
                # Знание из инцидента (по умолчанию выключено — включается в /settings).
                if config.auto_reindex_after_incident:
                    try:
                        note_info = await asyncio.to_thread(
                            self._knowledge_saver,
                            info["service"],
                            incident_id,
                            incident.summary,
                            result.root_cause,
                            result.recommendation,
                        )
                        print(
                            f"[ai_worker] инцидент #{incident_id}: знание → {note_info}"
                        )
                        if on_knowledge_saved is not None:
                            on_knowledge_saved()
                    except Exception as exc:  # noqa: BLE001 — не ломаем успешный разбор
                        print(
                            f"[ai_worker] инцидент #{incident_id}: не удалось сохранить знание: {exc}"
                        )
                print(
                    f"[ai_worker] инцидент #{incident_id}: done | шагов={result.steps} | "
                    f"токенов={result.tokens_used}"
                )
                try:
                    await asyncio.to_thread(
                        self._notifier.notify_incident_finished,
                        incident_id,
                        info["service"],
                        True,
                        None,
                    )
                except Exception:  # noqa: BLE001
                    pass
                return True

            # Ошибка / невалидный отчёт: фиксируем failed-анализ и решаем retry.
            error_text = error_text or "неизвестная ошибка"
            tokens = result.tokens_used if result is not None else 0
            steps = result.steps if result is not None else 0
            recommendation = None
            if result is not None:
                recommendation = result.recommendation or error_text
            update_values = {
                "claimed_by": None,
                "claimed_at": None,
                "last_error": error_text,
            }
            delay: Optional[float] = None
            if retryable and attempts < max(1, int(config.max_attempts)):
                delay = float(config.retry_backoff_seconds) * (2 ** max(0, attempts - 1))
                update_values.update(
                    {
                        "status": "pending",
                        "next_retry_at": now + timedelta(seconds=delay),
                    }
                )
            else:
                update_values.update(
                    {
                        "status": "failed",
                        "resolved_at": now,
                        "next_retry_at": None,
                    }
                )
            fenced = await repo.fenced_update(
                incident_id, self.worker_id, update_values
            )
            if not fenced:
                print(
                    f"[ai_worker] инцидент #{incident_id}: lease потерян — "
                    "failed-анализ не записываю"
                )
                return False
            # Промежуточные retry не плодим отдельными анализами: запись
            # ai_analyses создаётся только для финального результата.
            if delay is None:
                analysis = AiAnalysis(
                    incident_id=incident_id,
                    ai_status="failed",
                    root_cause=result.root_cause if result is not None else None,
                    recommendation=recommendation or error_text,
                    tokens_used=tokens,
                    steps=steps,
                    error=error_text,
                )
                await repo.save_analysis(analysis)
            else:
                # отложенный retry: фиксируем fenced-обновление без анализа
                await repo.commit()
            if delay is not None:
                print(
                    f"[ai_worker] инцидент #{incident_id}: ошибка — retry через "
                    f"{delay:.0f} с ({error_text})"
                )
            else:
                print(f"[ai_worker] инцидент #{incident_id}: failed ({error_text})")
            try:
                await asyncio.to_thread(
                    self._notifier.notify_incident_finished,
                    incident_id,
                    info["service"],
                    False,
                    error_text,
                )
            except Exception:  # noqa: BLE001
                pass
            return False


async def process_incident(
    incident_id: int,
    llm: ChatModel,
    config: AiConfig,
    rag,
    *,
    worker_id: str = WORKER_ID,
    on_knowledge_saved: Optional[Callable[[], None]] = None,
) -> bool:
    """Совместимая функция: разобрать один инцидент через ``IncidentProcessor``."""
    processor = IncidentProcessor(llm, config, rag, worker_id=worker_id)
    return await processor.process(incident_id, on_knowledge_saved=on_knowledge_saved)
