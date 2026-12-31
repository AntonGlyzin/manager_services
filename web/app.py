"""Точка входа веб-приложения (тонкая обёртка над ``web.factory``).

Реализация живёт в ``web.factory.create_app`` и роутерах ``web.routers``;
здесь остаётся совместимый объект ``app`` для uvicorn (``web.app:app``) и
реэкспорт зависимостей, которые импортируют существующие тесты/скрипты.
"""

from __future__ import annotations

from observability import init_sentry
from runtime import get_process_manager
from web.deps import get_session
from web.factory import create_app

# Sentry включается только если задан SENTRY_DSN (иначе no-op).
init_sentry("web")

app = create_app()

__all__ = ["app", "create_app", "get_process_manager", "get_session"]
