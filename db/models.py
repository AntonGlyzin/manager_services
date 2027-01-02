"""Модели слоя данных (SQLAlchemy 2.0).

Основные таблицы: ``services``, ``incidents``,
``ai_analyses``, ``restart_history``. Хранилище — SQLite (``data/app.db``),
режим WAL настраивается в ``db/session.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    """Текущее время в UTC (единый формат для всех таблиц)."""
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Базовый класс для всех ORM-моделей."""


class Service(Base):
    """Наблюдаемый сервис (svc_auth, svc_orders, ...)."""

    __tablename__ = "services"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="unknown")
    last_restart_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # путь к исходникам сервиса (файл или каталог) — строка, без привязки к ФС
    source_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # тип логирования сервиса: python_logging | sitecustomize | custom
    logging_type: Mapped[str] = mapped_column(
        String(32), default="python_logging", nullable=False
    )
    # команда запуска процесса сервиса (необязательно: по умолчанию python main.py
    # из каталога source_path или python <source_path>, если это .py-файл)
    start_command: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # запускать сервис автоматически вместе с веб-приложением
    autostart: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    # режим сервиса: managed (процесс запускает консоль) | external (внешний exe/URL)
    mode: Mapped[str] = mapped_column(String(16), default="managed", nullable=False)
    # URL health-check для внешнего сервиса (GET, 2xx/3xx = жив)
    health_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # push-режим: сервис сам шлёт POST /api/services/<name>/heartbeat
    last_heartbeat_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_payload: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # управление push-сервисом по имени службы/процесса:
    # none | windows_service | systemd | pm2
    control_type: Mapped[str] = mapped_column(
        String(32), default="none", nullable=False
    )
    # имя Windows-службы / systemd unit / процесса pm2
    control_target: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # время последнего ручного управления (окно тишины для heartbeat TTL)
    last_control_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    incidents: Mapped[list["Incident"]] = relationship(back_populates="service")


class Incident(Base):
    """Инцидент. Поле ``status`` — это и есть очередь AI Worker:

    ``pending`` (ждёт) → ``analyzing`` (в работе) → ``done`` / ``failed``.
    """

    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    summary: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # --- lease/claim очереди AI Worker ---
    claimed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    service: Mapped["Service"] = relationship(back_populates="incidents")
    analyses: Mapped[list["AiAnalysis"]] = relationship(back_populates="incident")


class AiAnalysis(Base):
    """Результат работы ИИ по инциденту (пишет AI Worker)."""

    __tablename__ = "ai_analyses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), index=True)
    ai_status: Mapped[str] = mapped_column(String(16), default="pending")  # done | failed
    root_cause: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    recommendation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    # количество шагов агента и текст ошибки (например, невалидный отчёт/LLM недоступна)
    steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    incident: Mapped["Incident"] = relationship(back_populates="analyses")


class RestartHistory(Base):
    """История перезапусков сервисов (для инструмента get_restart_history)."""

    __tablename__ = "restart_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"), index=True)
    incident_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("incidents.id"), nullable=True
    )
    restarted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
