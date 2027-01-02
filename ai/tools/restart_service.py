"""Инструмент: перезапуск сервиса (в MVP отключён: ИИ только рекомендует)."""

from __future__ import annotations

import asyncio
import subprocess
from typing import Optional

from app_config import get_settings_store
from db.repositories import ServiceRepository

from .base import AgentTool, ToolContext, _dumps, _get_service


class RestartServiceTool(AgentTool):
    """Перезапуск сервиса (в MVP отключён: ИИ только рекомендует)."""

    name = "restart_service"
    category = "actions"
    description = (
        "Перезапускает сервис. В MVP отключён: ИИ только рекомендует, а не "
        "исполняет. Используй только при явном запросе с подтверждением."
    )
    description_en = (
        "Restarts a service. Disabled by default: AI only recommends and does "
        "not execute actions. Use only on explicit confirmed request."
    )
    param_descriptions_en = {
        "service_name": "Service name",
        "reason": "Restart reason",
    }
    parameters = {
        "type": "object",
        "properties": {
            "service_name": {"type": "string", "description": "Имя сервиса"},
            "reason": {"type": "string", "description": "Причина перезапуска"},
        },
        "required": ["service_name", "reason"],
    }

    @classmethod
    def enabled(cls, ctx: Optional[ToolContext] = None) -> bool:
        return bool(ctx is not None and ctx.allow_restart)

    async def run(self, service_name: str, reason: str) -> str:
        # MVP: ИИ только рекомендует, не исполняет. Включается ALLOW_RESTART=1.
        if not self.ctx.allow_restart:
            return _dumps(
                {
                    "status": "disabled",
                    "message": (
                        "restart_service отключён (MVP: ИИ только рекомендует). "
                        "Передайте рекомендацию инженеру."
                    ),
                }
            )
        allowed_raw = get_settings_store().get("ALLOW_RESTART_SERVICES", "")
        allowed = {
            item.strip() for item in str(allowed_raw).split(",") if item.strip()
        }
        if allowed and service_name not in allowed:
            return _dumps(
                {
                    "status": "disabled",
                    "message": (
                        f"service '{service_name}' is not in ALLOW_RESTART_SERVICES"
                    ),
                }
            )
        svc = await _get_service(self.ctx.session, service_name)
        if svc is None:
            return _dumps({"error": f"service '{service_name}' not found"})
        proc = await asyncio.to_thread(
            subprocess.run,
            ["pm2", "restart", service_name],
            capture_output=True,
            text=True,
        )
        ok = proc.returncode == 0
        if ok:
            await ServiceRepository(self.ctx.session).record_restart(
                svc,
                incident_id=self.ctx.incident_id,
                reason=f"ai: {reason}",
            )
        return _dumps(
            {
                "status": "restarted" if ok else "failed",
                "service": service_name,
                "returncode": proc.returncode,
            }
        )
