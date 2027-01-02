"""Готовые сценарии инцидентов (базовые тестовые инциденты и simulate_incident).

Каждый сценарий самодостаточен: у него есть сервис по умолчанию, сводка и
строка лога ошибки, которая добавляется в ``logs/<service>.err.log`` при
создании тестового инцидента — чтобы AI Worker мог взять лог инструментом
``get_recent_logs`` и разобрать его.
"""

from __future__ import annotations

# Ключ → описание базового тестового инцидента.
TEST_INCIDENTS: dict[str, dict[str, str]] = {
    "gateway_timeout": {
        "title": "Таймаут платёжного шлюза",
        "service": "svc_payments",
        "summary": (
            "Таймаут платёжного шлюза на gw-1: payment gateway timeout on gw-1 "
            "for order 12345, заказы зависли в payment pending"
        ),
        "log_level": "ERROR",
        "log_message": "payment gateway timeout on gw-1 for order 12345",
    },
    "brute_force": {
        "title": "Brute force: входы и JWT",
        "service": "svc_auth",
        "summary": (
            "Много неудачных попыток входа и ошибок invalid JWT signature "
            "за короткое время"
        ),
        "log_level": "ERROR",
        "log_message": (
            "invalid JWT signature: token rejected for user=admin from "
            "203.0.113.45 (failed login attempts: 142)"
        ),
    },
    "reports_oom": {
        "title": "Падение отчётов (OOM)",
        "service": "svc_reports",
        "summary": (
            "svc_reports падает с report worker out of memory, pm2 перезапускает "
            "его, счётчик рестартов растёт"
        ),
        "log_level": "CRITICAL",
        "log_message": (
            "report worker out of memory: MemoryError while generating report 8842"
        ),
    },
    "smtp_outage": {
        "title": "Недоступен SMTP",
        "service": "svc_notifications",
        "summary": (
            "SMTP connection refused на smtp-1, очередь писем растёт, "
            "пользователи не получают email"
        ),
        "log_level": "ERROR",
        "log_message": (
            "smtp connection refused on smtp-1:25; smtp retry queue size=128"
        ),
    },
    "db_timeout": {
        "title": "Таймаут базы данных заказов",
        "service": "svc_orders",
        "summary": (
            "Ошибки заказа: order failed: db timeout on db-2, оформление заказов падает"
        ),
        "log_level": "ERROR",
        "log_message": "order 7781 failed: db timeout on db-2 (query exceeded 5000 ms)",
    },
}

# Ключ → (имя сервиса, сводка инцидента) — совместимый формат.
INCIDENT_PRESETS: dict[str, tuple[str, str]] = {
    key: (data["service"], data["summary"])
    for key, data in TEST_INCIDENTS.items()
}

# Человекочитаемые названия сценариев для интерфейса.
PRESET_TITLES: dict[str, str] = {
    key: data["title"] for key, data in TEST_INCIDENTS.items()
}


def list_test_scenarios() -> list[dict[str, str]]:
    """Базовые тестовые инциденты в порядке объявления (для API и UI)."""
    return [
        {
            "key": key,
            "title": data["title"],
            "service": data["service"],
            "summary": data["summary"],
            "log_level": data["log_level"],
            "log_message": data["log_message"],
        }
        for key, data in TEST_INCIDENTS.items()
    ]


def get_test_scenario(key: str) -> dict[str, str] | None:
    """Сценарий по ключу или None."""
    data = TEST_INCIDENTS.get(str(key or "").strip())
    if data is None:
        return None
    return {
        "key": str(key).strip(),
        "title": data["title"],
        "service": data["service"],
        "summary": data["summary"],
        "log_level": data["log_level"],
        "log_message": data["log_message"],
    }
