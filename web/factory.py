"""Фабрика FastAPI-приложения: composition root, lifespan, middleware, роутеры."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from ai.tools import discover_tools
from app_config import ensure_env_file
from application.health_monitor import ServiceHealthMonitor
from application.log_incident_watcher import LogIncidentWatcher
from application.status_reconciler import StatusReconciler
from plugins import discover_plugins
from db.repositories import ServiceRepository
from db.session import SessionLocal, init_db
from web.admin import setup_admin
from web.container import AppContainer, build_container
from web.errors import install_exception_handlers
from web.routers import (
    auth,
    incidents,
    monitoring,
    pages,
    plugins,
    processes,
    services,
    settings,
    tools,
)
from web.security import install_middlewares


def create_app(container: Optional[AppContainer] = None) -> FastAPI:
    """Создать приложение с внедрёнными зависимостями (удобно для тестов)."""
    app_container = container if container is not None else build_container()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        """Инициализировать БД и поднять дочерние процессы (worker/LLM/сервисы)."""
        ensure_env_file()
        # подхватить пользовательские инструменты/плагины в момент старта
        discover_tools(force=True)
        discover_plugins(force=True)
        await init_db()
        reconciler = StatusReconciler(
            app_container.process_manager, notifier=app_container.notifier
        )
        health_monitor = ServiceHealthMonitor(notifier=app_container.notifier)
        log_watcher = LogIncidentWatcher(notifier=app_container.notifier)
        try:
            manager = app_container.process_manager
            async with SessionLocal() as session:
                services_list = await ServiceRepository(session).list()
                payloads = [
                    {
                        "name": s.name,
                        "source_path": s.source_path or "",
                        "start_command": s.start_command or "",
                        "autostart": bool(s.autostart),
                        "mode": s.mode or "managed",
                    }
                    for s in services_list
                ]
            await asyncio.to_thread(manager.sync_services, payloads)
            await asyncio.to_thread(manager.autostart)
        except Exception as exc:  # noqa: BLE001 — не роняем веб из-за автозапуска
            print(f"[web] автозапуск процессов не удался: {exc}")
        reconciler.start()
        health_monitor.start()
        log_watcher.start()
        try:
            yield
        finally:
            await log_watcher.stop()
            await health_monitor.stop()
            await reconciler.stop()
            try:
                await asyncio.to_thread(app_container.process_manager.shutdown)
            except Exception as exc:  # noqa: BLE001
                print(f"[web] остановка процессов: {exc}")

    app = FastAPI(title="иМС", version="0.5.0", lifespan=lifespan)
    app.state.container = app_container
    install_exception_handlers(app)
    install_middlewares(app, app_container.metrics)
    setup_admin(app)
    static_dir = Path(__file__).resolve().parent / "static"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    for router in (
        auth.router,
        monitoring.router,
        services.router,
        incidents.router,
        processes.router,
        plugins.router,
        settings.router,
        tools.router,
        pages.router,
    ):
        app.include_router(router)
    return app
