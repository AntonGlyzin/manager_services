"""Модели слоя данных (SQLAlchemy 2.0).

Таблицы из архитектурного решения (п.9): ``services``, ``incidents``,
``ai_analyses``, ``restart_history``. Хранилище — SQLite (``data/app.db``),
режим WAL настраивается в ``db/session.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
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
