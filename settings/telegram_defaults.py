"""Шаблоны Telegram-сообщений по умолчанию (общие для схемы и notifier'а)."""

from __future__ import annotations

DEFAULT_TG_INCIDENT_CREATED = (
    "🚨 Инцидент #{incident_id} создан\n"
    "Сервис: {service_name}\n"
    "Сводка: {summary}"
)

DEFAULT_TG_INCIDENT_DONE = "✅ Инцидент #{incident_id} разобран\nСервис: {service_name}"

DEFAULT_TG_INCIDENT_FAILED = (
    "⚠️ Инцидент #{incident_id} не разобран\n"
    "Сервис: {service_name}\n"
    "Ошибка: {error}"
)

DEFAULT_TG_SERVICE_STATUS = "{icon} Сервис {service_name}: {old_status} → {new_status}"
