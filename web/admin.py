"""SQLAdmin — админка поверх SQLAlchemy-моделей.

Формы админки не обходят правила веб-консоли:
- имя/тип логирования сервиса валидируются теми же правилами, что и в API;
- после создания/изменения/удаления сервиса ProcessManager синхронизируется
  с БД, а действие пишется в аудит-лог;
- у инцидентов/анализов/истории перезапусков редактируются только статусы,
  создание отключено (данные создаёт воркер/веб-консоль).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, List

from sqladmin import Admin, ModelView
from sqlalchemy import select
from wtforms.validators import ValidationError

from app_validation import RESERVED_SERVICE_NAMES, is_valid_service_name
from audit_log import log_audit
from db.models import AiAnalysis, Incident, RestartHistory, Service
from db.session import SessionLocal, engine
from logscan import LOG_PARSERS
from runtime import get_process_manager

ADMIN_TEMPLATES_DIR = Path(__file__).resolve().parent / "admin_templates"


def _validate_service_name(form, field) -> None:
    """Валидатор WTForms: имя сервиса по тем же правилам, что и в API."""
    name = (field.data or "").strip()
    if not is_valid_service_name(name):
        raise ValidationError(
            "имя сервиса: латиница/цифры/._-, начинается с буквы или цифры, до 64 символов"
        )
    if name in RESERVED_SERVICE_NAMES:
        raise ValidationError(f"имя '{name}' зарезервировано для процесса консоли")


def _validate_logging_type(form, field) -> None:
    """Валидатор WTForms: тип логирования из реестра парсеров."""
    if field.data not in LOG_PARSERS:
        raise ValidationError(
            f"неизвестный тип логирования: {field.data!r}; доступны: "
            + ", ".join(sorted(LOG_PARSERS))
        )


async def _services_payload() -> List[Dict[str, Any]]:
    """Прочитать сервисы из БД в формате для ProcessManager.sync_services."""
    async with SessionLocal() as session:
        rows = (await session.scalars(select(Service).order_by(Service.id))).all()
    return [
        {
            "name": row.name,
            "source_path": row.source_path or "",
            "start_command": row.start_command or "",
            "autostart": bool(row.autostart),
            "mode": row.mode or "managed",
        }
        for row in rows
    ]


async def _sync_services_manager() -> None:
    """Привести ProcessManager в соответствие с текущей таблицей services."""
    payload = await _services_payload()
    manager = get_process_manager()
    await asyncio.to_thread(manager.sync_services, payload)


class ServiceAdmin(ModelView, model=Service):
    name = "Сервис"
    name_plural = "Сервисы"
    icon = "fa-solid fa-server"
    column_list = [
        Service.id,
        Service.name,
        Service.status,
        Service.source_path,
        Service.logging_type,
        Service.last_restart_at,
    ]
    column_searchable_list = [Service.name, Service.source_path]
    # статус/время рестарта ведёт ProcessManager — из формы их не меняем
    form_excluded_columns = [
        Service.incidents,
        Service.status,
        Service.last_restart_at,
    ]
    form_args = {
        "name": {"validators": [_validate_service_name]},
        "logging_type": {"validators": [_validate_logging_type]},
    }

    async def after_model_change(
        self, data: dict, model: Any, is_created: bool, request: Any
    ) -> None:
        await _sync_services_manager()
        log_audit(
            "admin.service.create" if is_created else "admin.service.update",
            service=model.name,
            source_path=model.source_path,
            start_command=model.start_command,
            autostart=bool(model.autostart),
        )

    async def after_model_delete(self, model: Any, request: Any) -> None:
        service_name = getattr(model, "name", None)
        service_id = getattr(model, "id", None)
        await _sync_services_manager()
        log_audit("admin.service.delete", service=service_name, service_id=service_id)


class IncidentAdmin(ModelView, model=Incident):
    name = "Инцидент"
    name_plural = "Инциденты"
    icon = "fa-solid fa-triangle-exclamation"
    can_create = False
    column_list = [
        Incident.id,
        Incident.service_id,
        Incident.summary,
        Incident.status,
        Incident.created_at,
        Incident.resolved_at,
    ]
    column_searchable_list = [Incident.summary, Incident.status]
    column_sortable_list = [Incident.id, Incident.created_at, Incident.status]
    form_columns = [Incident.status]

    async def after_model_change(
        self, data: dict, model: Any, is_created: bool, request: Any
    ) -> None:
        log_audit("admin.incident.update", id=getattr(model, "id", None),
                  status=getattr(model, "status", None))

    async def after_model_delete(self, model: Any, request: Any) -> None:
        log_audit("admin.incident.delete", id=getattr(model, "id", None))


class AiAnalysisAdmin(ModelView, model=AiAnalysis):
    name = "Анализ ИИ"
    name_plural = "Анализы ИИ"
    icon = "fa-solid fa-robot"
    can_create = False
    column_list = [
        AiAnalysis.id,
        AiAnalysis.incident_id,
        AiAnalysis.ai_status,
        AiAnalysis.tokens_used,
        AiAnalysis.created_at,
    ]
    form_columns = [AiAnalysis.ai_status]

    async def after_model_change(
        self, data: dict, model: Any, is_created: bool, request: Any
    ) -> None:
        log_audit("admin.ai_analysis.update", id=getattr(model, "id", None),
                  ai_status=getattr(model, "ai_status", None))

    async def after_model_delete(self, model: Any, request: Any) -> None:
        log_audit("admin.ai_analysis.delete", id=getattr(model, "id", None))


class RestartHistoryAdmin(ModelView, model=RestartHistory):
    name = "Перезапуск"
    name_plural = "История перезапусков"
    icon = "fa-solid fa-rotate"
    can_create = False
    can_edit = False
    column_list = [
        RestartHistory.id,
        RestartHistory.service_id,
        RestartHistory.incident_id,
        RestartHistory.restarted_at,
        RestartHistory.reason,
    ]

    async def after_model_delete(self, model: Any, request: Any) -> None:
        log_audit("admin.restart.delete", id=getattr(model, "id", None))


def setup_admin(app) -> Admin:
    """Подключить SQLAdmin к приложению на /admin."""
    admin = Admin(
        app,
        engine,
        title="iMS — админка",
        templates_dir=str(ADMIN_TEMPLATES_DIR),
    )
    admin.add_view(ServiceAdmin)
    admin.add_view(IncidentAdmin)
    admin.add_view(AiAnalysisAdmin)
    admin.add_view(RestartHistoryAdmin)
    return admin
