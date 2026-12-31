"""Совместимый реэкспорт менеджера фоновых задач (переехал в ``application``)."""

from __future__ import annotations

from application.jobs import Job, JobConflict, JobManager, jobs

__all__ = ["Job", "JobConflict", "JobManager", "jobs"]
