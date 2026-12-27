"""SQLAdmin — админка поверх SQLAlchemy-моделей (п.2 решения)."""

from __future__ import annotations

from sqladmin import Admin, ModelView

from db.models import AiAnalysis, Incident, RestartHistory, Service
from db.session import engine


class ServiceAdmin(ModelView, model=Service):
    name = "Сервис"
    name_plural = "Сервисы"
    icon = "fa-solid fa-server"
    column_list = [Service.id, Service.name, Service.status, Service.last_restart_at]
    column_searchable_list = [Service.name]
    form_excluded_columns = [Service.incidents]


class IncidentAdmin(ModelView, model=Incident):
    name = "Инцидент"
    name_plural = "Инциденты"
    icon = "fa-solid fa-triangle-exclamation"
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
    form_excluded_columns = [Incident.service, Incident.analyses]


class AiAnalysisAdmin(ModelView, model=AiAnalysis):
    name = "Анализ ИИ"
    name_plural = "Анализы ИИ"
    icon = "fa-solid fa-robot"
    column_list = [
        AiAnalysis.id,
        AiAnalysis.incident_id,
        AiAnalysis.ai_status,
        AiAnalysis.tokens_used,
        AiAnalysis.created_at,
    ]
    form_excluded_columns = [AiAnalysis.incident]


class RestartHistoryAdmin(ModelView, model=RestartHistory):
    name = "Перезапуск"
    name_plural = "История перезапусков"
    icon = "fa-solid fa-rotate"
    column_list = [
        RestartHistory.id,
        RestartHistory.service_id,
        RestartHistory.incident_id,
        RestartHistory.restarted_at,
        RestartHistory.reason,
    ]


def setup_admin(app) -> Admin:
    """Подключить SQLAdmin к приложению на /admin."""
    admin = Admin(app, engine, title="manager_services — админка")
    admin.add_view(ServiceAdmin)
    admin.add_view(IncidentAdmin)
    admin.add_view(AiAnalysisAdmin)
    admin.add_view(RestartHistoryAdmin)
    return admin
