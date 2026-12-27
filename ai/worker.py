"""AI Worker — отдельный процесс (п.1/п.3 решения).

Забирает из очереди (таблица ``incidents``, статус ``pending``) инциденты,
прогоняет агентный цикл (RAG + LLM + tool calling), пишет результат в
``ai_analyses`` и меняет статус инцидента на ``done`` / ``failed``.

Очередь: в архитектурном решении — Redis; здесь (Windows, без Redis) очередь —
таблица ``incidents`` со статусами pending/analyzing/done/failed. Смысл тот же:
FastAPI/скрипт кладёт задачу, отдельный процесс её разбирает.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from ai.agent import run_agent
from ai.config import AiConfig
from ai.llm import LlmClient, LlmUnavailable
from ai.tools import ToolContext, build_tools
from db.models import AiAnalysis, Incident, Service
from db.session import SessionLocal, init_db
from observability import capture_exception, init_sentry


def _load_rag():
    """Загрузить RAG-индекс (Неделя 2); при отсутствии вернуть None."""
    try:
        from rag.config import RagConfig
        from rag.pipeline import RagPipeline

        pipeline = RagPipeline(RagConfig())
        pipeline.load()
        return pipeline
    except Exception as exc:  # noqa: BLE001
        print(f"[ai_worker] RAG недоступен: {exc}")
        return None


async def process_incident(incident_id: int, config: AiConfig, rag) -> bool:
    """Разобрать один инцидент. True — успех (ai_status=done)."""
    async with SessionLocal() as session:
        incident = await session.get(Incident, incident_id)
        if incident is None or incident.status != "pending":
            return False
        service = await session.get(Service, incident.service_id)

        incident.status = "analyzing"
        await session.commit()

        info = {
            "id": incident.id,
            "service": service.name if service else "unknown",
            "summary": incident.summary,
            "created_at": incident.created_at.isoformat() if incident.created_at else "",
        }
        ctx = ToolContext(
            session=session,
            logs_dir=config.logs_dir,
            rag=rag,
            allow_restart=config.allow_restart,
        )
        tools = build_tools(ctx)
        llm = LlmClient(config)

        print(f"[ai_worker] инцидент #{incident_id}: старт ({info['service']})")
        try:
            result = await run_agent(info, llm, tools, config.max_steps)
        except LlmUnavailable as exc:
            analysis = AiAnalysis(
                incident_id=incident_id,
                ai_status="failed",
                root_cause=None,
                recommendation=f"LLM unavailable: {exc}",
                tokens_used=0,
            )
            incident.status = "failed"
            session.add(analysis)
            await session.commit()
            print(f"[ai_worker] инцидент #{incident_id}: LLM недоступна — failed")
            return False
        except Exception as exc:  # noqa: BLE001
            capture_exception(exc)
            analysis = AiAnalysis(
                incident_id=incident_id,
                ai_status="failed",
                root_cause=None,
                recommendation=f"worker error: {exc}",
                tokens_used=0,
            )
            incident.status = "failed"
            session.add(analysis)
            await session.commit()
            print(f"[ai_worker] инцидент #{incident_id}: ошибка — failed ({exc})")
            return False

        analysis = AiAnalysis(
            incident_id=incident_id,
            ai_status="done",
            root_cause=result.root_cause,
            recommendation=result.recommendation,
            tokens_used=result.tokens_used,
        )
        incident.status = "done"
        incident.resolved_at = datetime.now(timezone.utc)
        session.add(analysis)
        await session.commit()
        print(
            f"[ai_worker] инцидент #{incident_id}: done | шагов={result.steps} | токенов={result.tokens_used}"
        )
        return True


async def _next_pending() -> int | None:
    async with SessionLocal() as session:
        return await session.scalar(
            select(Incident.id)
            .where(Incident.status == "pending")
            .order_by(Incident.id)
            .limit(1)
        )


async def run_once(config: AiConfig, *, drain: bool = True) -> int:
    """Обработать pending-инциденты: drain=True — все, иначе один."""
    await init_db()
    rag = _load_rag()
    processed = 0
    while True:
        incident_id = await _next_pending()
        if incident_id is None:
            break
        await process_incident(incident_id, config, rag)
        processed += 1
        if not drain:
            break
    if processed == 0:
        print("[ai_worker] pending-инцидентов нет")
    return processed


async def run_loop(config: AiConfig) -> None:
    """Режим демона: опрашивать очередь и разбирать новые инциденты."""
    await init_db()
    rag = _load_rag()
    print(
        f"[ai_worker] запущен; опрос каждые {config.poll_interval} с; LLM={config.llm_base_url}"
    )
    while True:
        incident_id = await _next_pending()
        if incident_id is None:
            await asyncio.sleep(config.poll_interval)
            continue
        await process_incident(incident_id, config, rag)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="AI Worker: разбор очереди инцидентов"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="обработать все pending-инциденты и выйти (по умолчанию)",
    )
    parser.add_argument("--loop", action="store_true", help="работать постоянно (polling)")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    # Sentry включается только если задан SENTRY_DSN (иначе no-op)
    init_sentry("ai_worker")

    config = AiConfig()
    if args.loop:
        try:
            asyncio.run(run_loop(config))
        except KeyboardInterrupt:
            pass
        return 0
    asyncio.run(run_once(config))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
