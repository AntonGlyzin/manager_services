"""Инструмент: история перезапусков сервиса."""

from __future__ import annotations

from db.repositories import IncidentRepository

from .base import AgentTool, _dumps, _get_service


class GetRestartHistoryTool(AgentTool):
    """История перезапусков сервиса."""

    name = "get_restart_history"
    category = "diagnostics"
    description = (
        "Возвращает историю перезапусков сервиса: когда и по какой причине "
        "его перезапускали."
    )
    description_en = (
        "Returns the service restart history: when and why it was restarted."
    )
    param_descriptions_en = {
        "service_name": "Service name, e.g. svc_reports",
        "limit": "How many recent restarts to return",
    }
    parameters = {
        "type": "object",
        "properties": {
            "service_name": {
                "type": "string",
                "description": "Имя сервиса, например svc_reports",
            },
            "limit": {
                "type": "integer",
                "description": "Сколько последних перезапусков вернуть",
                "default": 10,
            },
        },
        "required": ["service_name"],
    }

    async def run(self, service_name: str, limit: int = 10) -> str:
        svc = await _get_service(self.ctx.session, service_name)
        if svc is None:
            return _dumps({"error": f"service '{service_name}' not found"})
        rows = await IncidentRepository(self.ctx.session).restart_history_for_service(
            svc.id, limit=limit
        )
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
