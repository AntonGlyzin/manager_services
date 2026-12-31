"""Фоновые задачи приложения (плагины, переиндексация, сбор логов).

Тяжёлые операции (эмбеддинги, разбор исходников) выполняются в отдельных
потоках, чтобы FastAPI оставался отзывчивым. У каждой задачи есть прогресс
(0–100), сообщение и результат; одновременно по одному ключу блокировки
(``lock_key``) может выполняться только одна задача — это защищает от
двойной переиндексации и параллельного сбора логов одного сервиса.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from observability import capture_exception

ProgressCallback = Callable[[float, str], None]
JobFunc = Callable[[ProgressCallback], Any]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JobConflict(RuntimeError):
    """Задача с таким же ключом блокировки уже выполняется."""

    def __init__(self, active_job: "Job"):
        super().__init__(f"задача уже выполняется: {active_job.title}")
        self.active_job = active_job


@dataclass
class Job:
    """Фоновая задача с прогрессом."""

    id: str
    kind: str
    title: str
    lock_key: str
    status: str = "queued"  # queued | running | done | error
    progress: float = 0.0
    message: str = "В очереди"
    result: Any = None
    error: Optional[str] = None
    created_at: datetime = field(default_factory=_utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None

    def to_dict(self) -> dict:
        """Снимок задачи для API/интерфейса."""
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "lock_key": self.lock_key,
            "status": self.status,
            "progress": round(float(self.progress), 1),
            "message": self.message,
            "result": self.result,
            "error": self.error,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }


class JobManager:
    """Потокобезопасный менеджер фоновых задач."""

    def __init__(self, max_history: int = 100) -> None:
        self._lock = threading.RLock()
        self._jobs: Dict[str, Job] = {}
        self._order: List[str] = []
        self._max_history = max_history

    def submit(
        self,
        kind: str,
        title: str,
        func: JobFunc,
        *,
        lock_key: Optional[str] = None,
    ) -> dict:
        """Запустить задачу в фоне; вернуть её снимок."""
        key = lock_key or kind
        with self._lock:
            active = self._active_for(key)
            if active is not None:
                raise JobConflict(active)
            job = Job(id=uuid.uuid4().hex[:12], kind=kind, title=title, lock_key=key)
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._trim()
            thread = threading.Thread(
                target=self._run,
                args=(job.id, func),
                name=f"job-{kind}",
                daemon=True,
            )
            thread.start()
            return job.to_dict()

    def _trim(self) -> None:
        while len(self._order) > self._max_history:
            old_id = self._order.pop(0)
            old = self._jobs.get(old_id)
            if old and old.status in ("queued", "running"):
                self._order.append(old_id)
                break
            self._jobs.pop(old_id, None)

    def _active_for(self, lock_key: str) -> Optional[Job]:
        for job_id in reversed(self._order):
            job = self._jobs.get(job_id)
            if job and job.lock_key == lock_key and job.status in ("queued", "running"):
                return job
        return None

    def _run(self, job_id: str, func: JobFunc) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "running"
            job.started_at = _utcnow()
            job.message = "Выполняется…"

        def report(percent: float, message: str) -> None:
            self.report(job_id, percent, message)

        # Фоновые задачи не должны «съедать» CPU у HTTP-цикла веб-консоли.
        from runtime.priority import lower_current_thread_priority

        restore_priority = lower_current_thread_priority()
        try:
            result = func(report)
        except Exception as exc:  # noqa: BLE001 — ошибка задачи не должна ронять сервер
            capture_exception(exc)
            with self._lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job.status = "error"
                    job.error = f"{type(exc).__name__}: {exc}"
                    job.message = "Ошибка"
                    job.finished_at = _utcnow()
            return
        finally:
            if restore_priority is not None:
                try:
                    restore_priority()
                except Exception:  # noqa: BLE001
                    pass

        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.status = "done"
                job.result = result
                job.progress = 100.0
                job.message = "Готово"
                job.finished_at = _utcnow()

    def report(self, job_id: str, percent: float, message: str) -> None:
        """Обновить прогресс задачи (вызывается из рабочего потока)."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            try:
                value = float(percent)
            except (TypeError, ValueError):
                value = job.progress
            job.progress = max(0.0, min(100.0, value))
            if message:
                job.message = str(message)

    def get(self, job_id: str) -> Optional[dict]:
        """Снимок задачи по id или None."""
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def list_recent(self, limit: int = 30) -> List[dict]:
        """Последние задачи (новые первыми)."""
        with self._lock:
            ids = list(reversed(self._order))[: max(1, min(int(limit), self._max_history))]
            return [self._jobs[i].to_dict() for i in ids if i in self._jobs]

    def active(self, lock_key: str) -> Optional[dict]:
        """Активная задача по ключу блокировки или None."""
        with self._lock:
            job = self._active_for(lock_key)
            return job.to_dict() if job else None


# Глобальный менеджер задач на процесс веб-приложения (для совместимости).
jobs = JobManager()
