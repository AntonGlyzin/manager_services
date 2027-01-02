"""Тесты очереди инцидентов: claim, lease, fencing, retry, знания."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select, update

from ai.config import AiConfig
from ai.llm import ChatResult, LlmClientError, LlmUnavailable
from ai.worker import (
    DebouncedReindexer,
    claim_next_incident,
    process_incident,
    requeue_stale_incidents,
)
from application.incident_queue import IncidentQueue
from conftest import unique_name
from db.models import AiAnalysis, Incident, Service
from db.session import SessionLocal, init_db


class FakeLLM:
    """Фейковый ChatModel: отдаёт заранее заданные ответы/исключения."""

    def __init__(self, config, outcomes):
        self.config = config
        self.outcomes = list(outcomes)

    async def chat(self, messages, tools=None, *, meta=None):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


async def _make_incident(summary: str = "test incident") -> tuple[int, int]:
    await init_db()
    async with SessionLocal() as session:
        svc = Service(name=unique_name("svc"), status="online")
        session.add(svc)
        await session.flush()
        inc = Incident(service_id=svc.id, summary=summary, status="pending")
        session.add(inc)
        await session.commit()
        return int(svc.id), int(inc.id)


async def test_claim_requeue_stale_and_max_attempts():
    _svc_id, inc_id = await _make_incident("claim test")
    assert await claim_next_incident("w1") == inc_id
    assert await claim_next_incident("w2") is None
    async with SessionLocal() as s:
        inc = await s.get(Incident, inc_id)
        assert inc.status == "analyzing" and inc.claimed_by == "w1" and inc.attempts == 1
        inc.claimed_at = datetime.now(timezone.utc) - timedelta(hours=1)
        await s.commit()
    assert await requeue_stale_incidents(lease_seconds=300, max_attempts=3) >= 1
    async with SessionLocal() as s:
        inc = await s.get(Incident, inc_id)
        assert inc.status == "pending" and inc.claimed_by is None

    # исчерпали попытки -> dead-letter failed
    assert await claim_next_incident("w1") == inc_id
    async with SessionLocal() as s:
        await s.execute(
            update(Incident)
            .where(Incident.id == inc_id)
            .values(attempts=3, claimed_at=datetime.now(timezone.utc) - timedelta(hours=1))
        )
        await s.commit()
    await requeue_stale_incidents(lease_seconds=300, max_attempts=3)
    async with SessionLocal() as s:
        inc = await s.get(Incident, inc_id)
        assert inc.status == "failed" and inc.last_error


async def test_fenced_commit_blocks_lost_lease():
    _svc_id, inc_id = await _make_incident("fencing")
    assert await claim_next_incident("wA") == inc_id
    # lease перехвачен другим воркером (как после requeue/reclaim)
    async with SessionLocal() as s:
        await s.execute(
            update(Incident)
            .where(Incident.id == inc_id)
            .values(claimed_by="wB", claimed_at=datetime.now(timezone.utc))
        )
        await s.commit()
    cfg = AiConfig()
    fake = FakeLLM(
        cfg,
        [ChatResult("ROOT CAUSE: x\nRECOMMENDATION: y", [], 1, 1, 2)],
    )
    ok = await process_incident(inc_id, fake, cfg, rag=None, worker_id="wA")
    assert ok is False
    async with SessionLocal() as s:
        inc = await s.get(Incident, inc_id)
        assert inc.status == "analyzing" and inc.claimed_by == "wB"
        analyses = list(
            (await s.scalars(select(AiAnalysis).where(AiAnalysis.incident_id == inc_id))).all()
        )
        assert analyses == []

    # теперь «настоящий» владелец wB завершает успешно
    ok = await process_incident(inc_id, fake, cfg, rag=None, worker_id="wB")
    assert ok is True
    async with SessionLocal() as s:
        inc = await s.get(Incident, inc_id)
        analyses = list(
            (await s.scalars(select(AiAnalysis).where(AiAnalysis.incident_id == inc_id))).all()
        )
        assert inc.status == "done"
        assert len(analyses) == 1 and analyses[0].ai_status == "done"
        assert analyses[0].steps == 1 and analyses[0].error is None


async def test_failure_retry_and_unfinished_agent():
    _svc_id, inc_id = await _make_incident("retry test")
    cfg = AiConfig()
    cfg.max_attempts = 2
    cfg.retry_backoff_seconds = 0.01
    cfg.auto_reindex_after_incident = False
    assert await claim_next_incident("w1") == inc_id
    ok = await process_incident(
        inc_id, FakeLLM(cfg, [LlmUnavailable("boom")]), cfg, rag=None, worker_id="w1"
    )
    assert ok is False
    async with SessionLocal() as s:
        inc = await s.get(Incident, inc_id)
        assert inc.status == "pending" and inc.next_retry_at is not None
        assert "LLM unavailable" in (inc.last_error or "")
    async with SessionLocal() as s:
        await s.execute(
            update(Incident).where(Incident.id == inc_id).values(next_retry_at=None)
        )
        await s.commit()
    assert await claim_next_incident("w1") == inc_id
    ok = await process_incident(
        inc_id, FakeLLM(cfg, [LlmClientError("bad key")]), cfg, rag=None, worker_id="w1"
    )
    assert ok is False
    async with SessionLocal() as s:
        inc = await s.get(Incident, inc_id)
        assert inc.status == "failed"
        # без дублирования префикса ошибки
        assert inc.last_error == "LLM request rejected: bad key"
        analyses = list(
            (await s.scalars(select(AiAnalysis).where(AiAnalysis.incident_id == inc_id))).all()
        )
        # промежуточный retry не создаёт отдельный failed-анализ — только финальный
        assert len(analyses) == 1 and analyses[0].ai_status == "failed"

    # незавершённый агент (max_steps) -> failed, а не done
    _svc2, inc2 = await _make_incident("unfinished")
    cfg2 = AiConfig()
    cfg2.max_attempts = 1
    cfg2.max_steps = 1

    class ToolCallLLM:
        def __init__(self, config):
            self.config = config

        async def chat(self, messages, tools=None, *, meta=None):
            return ChatResult(
                "", [{"id": "c1", "name": "unknown_tool", "arguments": "{}"}], 1, 1, 2
            )

    assert await claim_next_incident("w1") == inc2
    ok = await process_incident(inc2, ToolCallLLM(cfg2), cfg2, rag=None, worker_id="w1")
    assert ok is False
    async with SessionLocal() as s:
        inc = await s.get(Incident, inc2)
        analyses = list(
            (await s.scalars(select(AiAnalysis).where(AiAnalysis.incident_id == inc2))).all()
        )
        assert inc.status == "failed"
        assert analyses[-1].ai_status == "failed" and analyses[-1].steps == 1


async def test_requeue_failed_llm_recovers_only_llm_errors():
    _svc1, rejected_id = await _make_incident("rejected")
    _svc2, unavailable_id = await _make_incident("unavailable")
    _svc3, other_id = await _make_incident("other failure")
    async with SessionLocal() as s:
        await s.execute(
            update(Incident)
            .where(Incident.id == rejected_id)
            .values(
                status="failed",
                last_error="LLM request rejected: Error code: 401 - bad key",
            )
        )
        await s.execute(
            update(Incident)
            .where(Incident.id == unavailable_id)
            .values(
                status="failed",
                last_error="LLM unavailable: LLM request failed: timeout",
            )
        )
        await s.execute(
            update(Incident)
            .where(Incident.id == other_id)
            .values(status="failed", last_error="agent returned empty report")
        )
        s.add(
            AiAnalysis(
                incident_id=unavailable_id,
                ai_status="failed",
                recommendation="LLM unavailable",
                error="LLM unavailable",
            )
        )
        await s.commit()

    queue = IncidentQueue()
    # При восстановлении доступности (без смены настроек) повторяем только
    # временные ошибки LLM, но не 400/401/403 и не прочие ошибки агента.
    assert await queue.requeue_failed_llm(include_rejected=False) == 1
    async with SessionLocal() as s:
        inc_unavail = await s.get(Incident, unavailable_id)
        inc_rejected = await s.get(Incident, rejected_id)
        inc_other = await s.get(Incident, other_id)
        assert inc_unavail.status == "pending" and inc_unavail.attempts == 0
        assert inc_rejected.status == "failed"
        assert inc_other.status == "failed"
        analyses = list(
            (
                await s.scalars(
                    select(AiAnalysis).where(AiAnalysis.incident_id == unavailable_id)
                )
            ).all()
        )
        assert analyses == []

    # Перезапуск воркера (смена ключа/провайдера) повторяет и rejected-ошибки.
    assert await queue.requeue_failed_llm(include_rejected=True) >= 1
    async with SessionLocal() as s:
        inc_rejected = await s.get(Incident, rejected_id)
        assert inc_rejected.status == "pending" and inc_rejected.attempts == 0
        assert inc_rejected.last_error is None
        # не оставляем pending-инциденты другим тестам общей тестовой БД
        await s.execute(
            update(Incident).where(Incident.status == "pending").values(status="done")
        )
        await s.commit()


async def test_knowledge_generation_is_opt_in():
    from rag.config import RagConfig

    knowledge_root = Path(RagConfig().knowledge_dir)
    cfg_off = AiConfig()
    cfg_off.auto_reindex_after_incident = False
    cfg_off.max_attempts = 1
    svc_off_id, inc_off = await _make_incident("knowledge off")
    assert await claim_next_incident("w1") == inc_off
    async with SessionLocal() as s:
        svc = await s.get(Service, svc_off_id)
        off_name = svc.name
    ok = await process_incident(
        inc_off,
        FakeLLM(cfg_off, [ChatResult("ROOT CAUSE: a\nRECOMMENDATION: b", [], 1, 1, 2)]),
        cfg_off,
        rag=None,
        worker_id="w1",
    )
    assert ok is True
    assert not (knowledge_root / off_name / "incidents.md").exists()

    # включаем опцию: заметка пишется, вызывается колбэк отложенной переиндексации
    cfg_on = AiConfig()
    cfg_on.auto_reindex_after_incident = True
    cfg_on.max_attempts = 1
    svc_on_id, inc_on = await _make_incident("## injected heading\nknowledge on")
    assert await claim_next_incident("w1") == inc_on
    async with SessionLocal() as s:
        svc = await s.get(Service, svc_on_id)
        on_name = svc.name
    reindexer = DebouncedReindexer(3600)
    ok = await process_incident(
        inc_on,
        FakeLLM(
            cfg_on,
            [
                ChatResult(
                    "ROOT CAUSE: bad ## thing\nRECOMMENDATION: fix\n\n## fake heading",
                    [],
                    1,
                    1,
                    2,
                )
            ],
        ),
        cfg_on,
        rag=None,
        worker_id="w1",
        on_knowledge_saved=reindexer.mark_dirty,
    )
    assert ok is True and reindexer._dirty is True  # noqa: SLF001
    note = knowledge_root / on_name / "incidents.md"
    assert note.exists()
    text = note.read_text(encoding="utf-8")
    assert f"## INC-{inc_on}" in text
    # пользовательский ввод/LLM-вывод не создают новых markdown-заголовков
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert len(headings) == 1
    assert "untrusted" in text.lower()
