"""Инструменты агента (tool calling, п.7 решения).

Инструмент — обычная функция с описанием и JSON-схемой аргументов. Модель
**не выполняет код**: она лишь просит вызвать инструмент по имени, а выполняет
наш Python-код (whitelist, без ``eval()``).

Набор (п.7): ``get_service_status``, ``get_recent_logs``, ``get_restart_history``,
``search_similar_incidents``, ``restart_service``.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Incident, RestartHistory, Service

_LEVEL_RANK = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}


@dataclass
class ToolContext:
    """Что доступно инструментам: сессия БД, каталог логов, RAG, флаг рестарта."""

    session: AsyncSession
    logs_dir: Path
    rag: Any = None
    allow_restart: bool = False


@dataclass
class Tool:
    """Инструмент: имя + описание + JSON-схема аргументов + async-функция."""

    name: str
    description: str
    parameters: dict
    func: Callable[..., Awaitable[str]]

    def schema(self) -> dict:
        """Схема в формате OpenAI tools (её видит модель)."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


async def _get_service(session: AsyncSession, name: str) -> Optional[Service]:
    return await session.scalar(select(Service).where(Service.name == name))


def _read_logs(logs_dir: Path, service_name: str, limit: int, min_level: str) -> list[dict]:
    """Прочитать последние JSONL-записи логов сервиса с фильтром по уровню."""
    threshold = _LEVEL_RANK.get(min_level.upper(), 0)
    records: list[dict] = []
    for suffix in (".out.log", ".err.log"):
        path = logs_dir / f"{service_name}{suffix}"
        if not path.exists():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines[-2000:]:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            lvl = str(rec.get("level", "INFO")).upper()
            if _LEVEL_RANK.get(lvl, 0) < threshold:
                continue
            records.append({k: rec.get(k) for k in ("ts", "level", "msg")})
    return records[-limit:]


def build_tools(ctx: ToolContext) -> dict[str, Tool]:
    """Собрать whitelist инструментов для данного контекста."""

    async def get_service_status(service_name: str) -> str:
        svc = await _get_service(ctx.session, service_name)
        if svc is None:
            return _dumps({"error": f"service '{service_name}' not found"})
        latest = await ctx.session.scalar(
            select(Incident)
            .where(Incident.service_id == svc.id)
            .order_by(Incident.id.desc())
            .limit(1)
        )
        return _dumps(
            {
                "service": svc.name,
                "status": svc.status,
                "last_restart_at": svc.last_restart_at,
                "latest_incident_status": latest.status if latest else None,
            }
        )

    async def get_recent_logs(
        service_name: str, limit: int = 20, min_level: str = "WARNING"
    ) -> str:
        logs = _read_logs(
            ctx.logs_dir, service_name, max(1, min(int(limit), 50)), min_level
        )
        return _dumps(
            {
                "service": service_name,
                "min_level": min_level,
                "count": len(logs),
                "logs": logs,
            }
        )

    async def get_restart_history(service_name: str, limit: int = 10) -> str:
        svc = await _get_service(ctx.session, service_name)
        if svc is None:
            return _dumps({"error": f"service '{service_name}' not found"})
        rows = (
            await ctx.session.scalars(
                select(RestartHistory)
                .where(RestartHistory.service_id == svc.id)
                .order_by(RestartHistory.restarted_at.desc())
                .limit(max(1, min(int(limit), 50)))
            )
        ).all()
        return _dumps(
            {
                "service": service_name,
                "restarts": [
                    {
                        "restarted_at": r.restarted_at,
                        "reason": r.reason,
                        "incident_id": r.incident_id,
                    }
                    for r in rows
                ],
            }
        )

    async def search_similar_incidents(query: str, top_k: int = 3) -> str:
        if ctx.rag is None:
            return _dumps({"error": "RAG index is not available"})
        try:
            results = await asyncio.to_thread(
                ctx.rag.search, query, rerank=True, top_k=max(1, min(int(top_k), 5))
            )
        except Exception as exc:  # noqa: BLE001
            return _dumps({"error": f"RAG search failed: {exc}"})
        return _dumps(
            {
                "query": query,
                "results": [
                    {"id": r.chunk.id, "text": r.chunk.text[:800]} for r in results
                ],
            }
        )

    async def restart_service(service_name: str, reason: str) -> str:
        # MVP: ИИ только рекомендует, не исполняет (п.3). Включается ALLOW_RESTART=1.
        if not ctx.allow_restart:
            return _dumps(
                {
                    "status": "disabled",
                    "message": "restart_service отключён (MVP: ИИ только рекомендует). Передайте рекомендацию инженеру.",
                }
            )
        svc = await _get_service(ctx.session, service_name)
        if svc is None:
            return _dumps({"error": f"service '{service_name}' not found"})
        import subprocess

        proc = await asyncio.to_thread(
            subprocess.run, ["pm2", "restart", service_name], capture_output=True, text=True
        )
        ok = proc.returncode == 0
        if ok:
            now = datetime.now(timezone.utc)
            svc.last_restart_at = now
            ctx.session.add(
                RestartHistory(
                    service_id=svc.id, incident_id=None, restarted_at=now, reason=f"ai: {reason}"
                )
            )
            await ctx.session.commit()
        return _dumps(
            {
                "status": "restarted" if ok else "failed",
                "service": service_name,
                "returncode": proc.returncode,
            }
        )

    tools = [
        Tool(
            name="get_service_status",
            description="Возвращает статус сервиса и время последнего перезапуска. Вызывай первым, чтобы понять состояние сервиса.",
            parameters={
                "type": "object",
                "properties": {
                    "service_name": {"type": "string", "description": "Имя сервиса, например svc_payments"}
                },
                "required": ["service_name"],
            },
            func=get_service_status,
        ),
        Tool(
            name="get_recent_logs",
            description="Возвращает последние записи логов сервиса (JSONL) с фильтром по минимальному уровню (INFO/WARNING/ERROR). Используй, чтобы увидеть реальные ошибки.",
            parameters={
                "type": "object",
                "properties": {
                    "service_name": {"type": "string", "description": "Имя сервиса, например svc_payments"},
                    "limit": {"type": "integer", "description": "Сколько последних записей вернуть (1-50)", "default": 20},
                    "min_level": {"type": "string", "enum": ["INFO", "WARNING", "ERROR"], "description": "Минимальный уровень", "default": "WARNING"},
                },
                "required": ["service_name"],
            },
            func=get_recent_logs,
        ),
        Tool(
            name="get_restart_history",
            description="Возвращает историю перезапусков сервиса: когда и по какой причине его перезапускали.",
            parameters={
                "type": "object",
                "properties": {
                    "service_name": {"type": "string", "description": "Имя сервиса, например svc_reports"},
                    "limit": {"type": "integer", "description": "Сколько последних перезапусков вернуть", "default": 10},
                },
                "required": ["service_name"],
            },
            func=get_restart_history,
        ),
        Tool(
            name="search_similar_incidents",
            description="Ищет в базе знаний похожие инциденты, шаблоны логов и правила (runbook). Используй, чтобы опереться на прошлый опыт и процедуры.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Поисковый запрос, например 'payment gateway timeout'"},
                    "top_k": {"type": "integer", "description": "Сколько результатов вернуть (1-5)", "default": 3},
                },
                "required": ["query"],
            },
            func=search_similar_incidents,
        ),
        Tool(
            name="restart_service",
            description="Перезапускает сервис. В MVP отключён: ИИ только рекомендует, а не исполняет. Используй только при явном запросе с подтверждением.",
            parameters={
                "type": "object",
                "properties": {
                    "service_name": {"type": "string", "description": "Имя сервиса"},
                    "reason": {"type": "string", "description": "Причина перезапуска"},
                },
                "required": ["service_name", "reason"],
            },
            func=restart_service,
        ),
    ]
    return {t.name: t for t in tools}
