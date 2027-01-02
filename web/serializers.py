"""Сериализация ORM-сущностей в JSON-словари для API и страниц."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Optional

from db.models import Incident, Service


def _as_utc(dt: datetime) -> datetime:
    """Привести дату к UTC.

    SQLite не хранит tzinfo для ``DateTime(timezone=True)`` и возвращает naive
    datetime, хотя в БД всегда пишется UTC (``db.models.utcnow``). Поэтому
    naive-значение трактуем как UTC, а не как локальное время.
    """
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(dt: Optional[datetime]) -> Optional[str]:
    """ISO-строка даты в UTC с явным смещением (или None)."""
    return _as_utc(dt).isoformat() if dt else None


def fmt_dt(value) -> str:
    """Формат даты для HTML-страниц в локальном часовом поясе пользователя."""
    if not value:
        return "—"
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if not isinstance(value, datetime):
            return str(value)
        return _as_utc(value).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return str(value)


def heartbeat_stats(raw: Optional[str]) -> dict:
    """Распарсить JSON-heartbeat push-сервиса (при ошибке — пустой словарь)."""
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def service_to_dict(svc: Service, knowledge: Optional[dict] = None) -> dict:
    """Представление сервиса для REST API."""
    return {
        "id": svc.id,
        "name": svc.name,
        "status": svc.status,
        "source_path": svc.source_path or "",
        "logging_type": svc.logging_type or "python_logging",
        "start_command": svc.start_command or "",
        "autostart": bool(svc.autostart),
        "mode": svc.mode or "managed",
        "health_url": svc.health_url or "",
        "control_type": svc.control_type or "none",
        "control_target": svc.control_target or "",
        "last_control_at": iso(svc.last_control_at),
        "last_heartbeat_at": iso(svc.last_heartbeat_at),
        "heartbeat": heartbeat_stats(svc.heartbeat_payload),
        "last_restart_at": iso(svc.last_restart_at),
        **(knowledge or {}),
    }


def incident_to_dict(inc: Incident, *, with_analyses: bool = True) -> dict:
    """Представление инцидента (с анализами ИИ) для REST API."""
    data = {
        "id": inc.id,
        "service": inc.service.name if inc.service else None,
        "summary": inc.summary,
        "status": inc.status,
        "created_at": iso(inc.created_at),
        "resolved_at": iso(inc.resolved_at),
    }
    if with_analyses:
        data["analyses"] = [
            {
                "id": a.id,
                "ai_status": a.ai_status,
                "root_cause": a.root_cause,
                "recommendation": a.recommendation,
                "tokens_used": a.tokens_used,
                "steps": a.steps,
                "error": a.error,
                "created_at": iso(a.created_at),
            }
            for a in inc.analyses
        ]
    return data
