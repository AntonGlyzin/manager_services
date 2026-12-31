"""Готовые сценарии инцидентов (для simulate_incident и дашборда)."""

from __future__ import annotations

# Ключ → (имя сервиса, сводка инцидента).
INCIDENT_PRESETS: dict[str, tuple[str, str]] = {
    "gateway_timeout": (
        "svc_payments",
        "Таймаут платёжного шлюза на gw-1: payment gateway timeout on gw-1 for order 12345, заказы зависли в payment pending",
    ),
    "brute_force": (
        "svc_auth",
        "Много неудачных попыток входа и ошибок invalid JWT signature за короткое время",
    ),
    "reports_oom": (
        "svc_reports",
        "svc_reports падает с report worker out of memory, pm2 перезапускает его, счётчик рестартов растёт",
    ),
    "smtp_outage": (
        "svc_notifications",
        "SMTP connection refused на smtp-1, очередь писем растёт, пользователи не получают email",
    ),
    "db_timeout": (
        "svc_orders",
        "Ошибки заказа: order failed: db timeout on db-2, оформление заказов падает",
    ),
}

# Человекочитаемые названия сценариев для интерфейса.
PRESET_TITLES: dict[str, str] = {
    "gateway_timeout": "Таймаут платёжного шлюза",
    "brute_force": "Brute force: входы и JWT",
    "reports_oom": "Падение отчётов (OOM)",
    "smtp_outage": "Недоступен SMTP",
    "db_timeout": "Таймаут базы данных заказов",
}
