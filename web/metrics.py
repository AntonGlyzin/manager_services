"""Метрики FastAPI-сервиса (по образцу модуля 4 курса, своими руками).

Считаем HTTP-метрики (запросы / ошибки / латентность) и отдаём их в формате
Prometheus на ``/metrics``. Бизнес-агрегаты (инциденты, токены) берутся из БД
на лету в ``/metrics`` и ``/stats``.
"""

from __future__ import annotations

import threading
import time
from typing import Any


class Metrics:
    """Потокобезопасный сборщик HTTP-метрик."""

    def __init__(self) -> None:
        # Замок нужен, потому что FastAPI обрабатывает запросы параллельно.
        self._lock = threading.Lock()
        self.requests_total = 0
        self.errors_total = 0
        self.latency_sum = 0.0
        self.latency_count = 0
        self.start_time = time.time()

    def observe(self, latency: float, error: bool = False) -> None:
        """Зафиксировать один запрос: длительность и факт ошибки (5xx)."""
        with self._lock:
            self.requests_total += 1
            self.latency_sum += latency
            self.latency_count += 1
            if error:
                self.errors_total += 1

    def snapshot(self) -> dict:
        """Текущие значения HTTP-метрик (для JSON-эндпоинта)."""
        with self._lock:
            avg = self.latency_sum / self.latency_count if self.latency_count else 0.0
            return {
                "requests_total": self.requests_total,
                "errors_total": self.errors_total,
                "avg_latency_seconds": round(avg, 4),
                "uptime_seconds": round(time.time() - self.start_time, 1),
            }


def render_prometheus(
    http: dict, business: dict[str, Any], llm_up: bool | None = None
) -> str:
    """Собрать текст в формате экспозиции Prometheus (HTTP + бизнес-метрики)."""
    lines: list[str] = []

    def add(name: str, mtype: str, help_text: str, values: list[tuple[str, float]]) -> None:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {mtype}")
        for labels, value in values:
            lines.append(f"{name}{labels} {value}")

    add("manager_http_requests_total", "counter", "Всего HTTP-запросов", [("", http["requests_total"])])
    add("manager_http_errors_total", "counter", "Всего HTTP-ошибок (5xx)", [("", http["errors_total"])])
    add("manager_http_latency_seconds_avg", "gauge", "Среднее время ответа", [("", http["avg_latency_seconds"])])
    add("manager_uptime_seconds", "gauge", "Время работы сервиса", [("", http["uptime_seconds"])])
    add("manager_services_total", "gauge", "Число сервисов", [("", business.get("services_total", 0))])
    add("manager_restarts_total", "gauge", "Число записей о перезапусках", [("", business.get("restarts_total", 0))])
    add("manager_tokens_used_total", "counter", "Суммарно токенов LLM", [("", business.get("tokens_used_total", 0))])

    inc = business.get("incidents_by_status", {})
    if inc:
        add(
            "manager_incidents_total",
            "gauge",
            "Инциденты по статусам",
            [(f'{{status="{k}"}}', v) for k, v in sorted(inc.items())],
        )
    an = business.get("ai_analyses_by_status", {})
    if an:
        add(
            "manager_ai_analyses_total",
            "gauge",
            "Результаты ИИ по статусам",
            [(f'{{ai_status="{k}"}}', v) for k, v in sorted(an.items())],
        )
    if llm_up is not None:
        add("manager_llm_up", "gauge", "Доступна ли локальная LLM (1/0)", [("", 1 if llm_up else 0)])

    return "\n".join(lines) + "\n"
