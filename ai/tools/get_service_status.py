"""Инструмент: статус сервиса и время последнего перезапуска."""

from __future__ import annotations

from db.repositories import IncidentRepository

from .base import AgentTool, _dumps, _get_service


class GetServiceStatusTool(AgentTool):
    """Статус сервиса и время последнего перезапуска."""

    name = "get_service_status"
    category = "diagnostics"
    description = (
        "Возвращает статус сервиса и время последнего перезапуска. "
        "Вызывай первым, чтобы понять состояние сервиса."
    )
    description_en = (
        "Returns service status and last restart time. "
        "Call it first to understand the service state."
    )
    param_descriptions_en = {
        "service_name": "Service name, e.g. svc_payments",
    }
    parameters = {
        "type": "object",
        "properties": {
            "service_name": {
                "type": "string",
                "description": "Имя сервиса, например svc_payments",
            }
        },
        "required": ["service_name"],
    }

    async def run(self, service_name: str) -> str:
        svc = await _get_service(self.ctx.session, service_name)
        if svc is None:
            return _dumps({"error": f"service '{service_name}' not found"})
        latest = await IncidentRepository(self.ctx.session).latest_for_service(svc.id)
        return _dumps(
            {
                "service": svc.name,
                "status": svc.status,
                "last_restart_at": svc.last_restart_at,
                "latest_incident_status": latest.status if latest else None,
            }
        )
