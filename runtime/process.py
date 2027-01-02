"""Управляемый дочерний процесс и построение команды запуска сервиса."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from app_paths import APP_DIR, LOGS_DIR, SUPERVISOR_DIR, is_frozen

from .lifecycle import ProcessState, resolve_state, transition
from .platform import CREATE_NO_WINDOW, assign_to_job, kill_process_tree

ROOT = APP_DIR

# Точки входа, которые ищем в каталоге исходников сервиса по умолчанию.
DEFAULT_ENTRYPOINTS = ("main.py", "app.py", "__main__.py", "run.py")


def python_script_command(*args: str) -> List[str]:
    """Команда запуска Python-скрипта (в frozen-exe — через скрытый режим exe)."""
    if is_frozen():
        return [sys.executable, "--python-script", *args]
    return [sys.executable, *args]


def split_command(text: str) -> List[str]:
    """Разобрать строку команды запуска (Windows/Unix-кавычки)."""
    raw = (text or "").strip()
    if not raw:
        return []
    parts = shlex.split(raw, posix=(os.name != "nt"))
    cleaned: List[str] = []
    for part in parts:
        if len(part) >= 2 and part[0] == part[-1] and part[0] in ("'", '"'):
            part = part[1:-1]
        cleaned.append(part)
    return cleaned


@dataclass
class ManagedProcess:
    """Дочерний процесс, которым управляет веб-приложение."""

    name: str
    title: str
    command: List[str]
    cwd: Path = ROOT
    env: Dict[str, str] = field(default_factory=dict)
    out_log: Path = field(default_factory=lambda: LOGS_DIR / "process.out.log")
    err_log: Path = field(default_factory=lambda: LOGS_DIR / "process.err.log")
    proc: Optional[subprocess.Popen] = None
    started_at: float = 0.0
    last_error: str = ""
    state: ProcessState = field(init=False, default=ProcessState.STOPPED)

    def __post_init__(self) -> None:
        self.state = resolve_state(
            running=self.is_running(),
            exit_code=None,
            last_error=self.last_error,
            proc_present=self.proc is not None,
        )

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _set_state(self, target: ProcessState) -> None:
        self.state = transition(self.state, target)

    def start(self) -> bool:
        """Запустить процесс, если он ещё не запущен."""
        if self.is_running():
            return False
        self._set_state(ProcessState.STARTING)
        self.out_log.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update(self.env)
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUTF8", "1")
        try:
            # при каждом старте начинаем логи с чистого листа (не тащим старый хвост)
            out_fh = self.out_log.open("w", encoding="utf-8", errors="replace")
            err_fh = self.err_log.open("w", encoding="utf-8", errors="replace")
            try:
                self.proc = subprocess.Popen(
                    self.command,
                    cwd=str(self.cwd),
                    env=env,
                    stdout=out_fh,
                    stderr=err_fh,
                    stdin=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                )
            finally:
                out_fh.close()
                err_fh.close()
            # Привязываем процесс к Job Object: при аварийном закрытии веба
            # (закрыли консоль) ОС сама завершит дочерние процессы и отпустит
            # файлы БД/логов.
            assign_to_job(self.proc)
            self.started_at = time.time()
            self.last_error = ""
            self._set_state(ProcessState.ONLINE)
            return True
        except Exception as exc:  # noqa: BLE001 — например, нет бинаря llama-server
            self.last_error = f"{type(exc).__name__}: {exc}"
            self._set_state(ProcessState.ERRORED)
            return False

    def stop(self, timeout: float = 5.0) -> bool:
        """Остановить процесс вместе с дочерними (terminate → kill)."""
        if not self.is_running():
            exit_code = self.proc.returncode if self.proc is not None else None
            self.proc = None
            self.state = resolve_state(
                running=False,
                exit_code=exit_code,
                last_error=self.last_error,
                proc_present=False,
            )
            return False
        assert self.proc is not None
        self._set_state(ProcessState.STOPPING)
        pid = self.proc.pid
        try:
            if os.name == "nt":
                kill_process_tree(pid, timeout=timeout)
                try:
                    self.proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=timeout)
            else:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.proc = None
            self._set_state(ProcessState.ERRORED)
            return False
        finally:
            self.proc = None
        self.state = ProcessState.STOPPED
        return True

    def restart(self) -> bool:
        """Перезапустить процесс."""
        self.stop()
        time.sleep(0.2)
        return self.start()

    def status(self) -> dict:
        """Статус процесса для API/дашборда."""
        running = self.is_running()
        exit_code = None
        if not running and self.proc is not None:
            exit_code = self.proc.returncode
        crashed = exit_code not in (None, 0)
        error = self.last_error
        if crashed and not error:
            error = f"процесс завершился с кодом {exit_code}"
        self.state = resolve_state(
            running=running,
            exit_code=exit_code,
            last_error=self.last_error,
            proc_present=self.proc is not None,
        )
        return {
            "name": self.name,
            "title": self.title,
            "source": "managed",
            "status": self.state.value,
            "pid": self.proc.pid if running and self.proc else None,
            "cpu": None,
            "memory": None,
            "restarts": None,
            "uptime_seconds": round(time.time() - self.started_at, 1) if running else 0.0,
            "error": error,
            "out_log": str(self.out_log),
            "err_log": str(self.err_log),
        }


def build_service_process(
    name: str,
    source_path: str,
    start_command: str = "",
) -> ManagedProcess:
    """Собрать описание управляемого процесса сервиса по его полям из БД.

    Если ``start_command`` задана — используем её; иначе выводим из
    ``source_path``: ``python main.py`` (или app.py/run.py/__main__.py) в
    каталоге исходников либо ``python <файл>`` для .py-файла.
    """
    safe_name = re.sub(r"[^\w.-]+", "_", name or "service")
    path = Path(source_path).expanduser() if (source_path or "").strip() else None
    cwd = ROOT
    command: List[str] = []
    error = ""
    explicit = (start_command or "").strip()

    def env_for_service() -> Dict[str, str]:
        existing = os.environ.get("PYTHONPATH", "")
        pythonpath = str(SUPERVISOR_DIR)
        if existing:
            pythonpath += os.pathsep + existing
        return {
            "PYTHONPATH": pythonpath,
            "SERVICE_NAME": name,
            "PROJECT_ROOT": str(ROOT),
            "PYINSTALLER_SUPPRESS_SPLASH_SCREEN": "1",
        }

    if explicit:
        command = split_command(explicit)
        if path and path.exists():
            cwd = path if path.is_dir() else path.parent
        if not command:
            error = "пустая команда запуска"
    elif path is None:
        error = "не указан путь к исходникам (source_path)"
    elif not path.exists():
        error = f"путь к исходникам не найден: {path}"
    elif path.is_dir():
        cwd = path
        entrypoint = next(
            (name for name in DEFAULT_ENTRYPOINTS if (path / name).is_file()), None
        )
        if entrypoint:
            command = python_script_command(entrypoint)
        else:
            error = (
                "в каталоге не найден main.py/app.py/__main__.py/run.py — "
                "укажите команду запуска вручную"
            )
    else:
        cwd = path.parent
        if path.suffix.lower() == ".py":
            command = python_script_command(str(path))
        else:
            command = [str(path)]

    proc = ManagedProcess(
        name=name,
        title="",
        command=command,
        cwd=cwd,
        env=env_for_service(),
        out_log=LOGS_DIR / f"{safe_name}.out.log",
        err_log=LOGS_DIR / f"{safe_name}.err.log",
    )
    if error:
        proc.last_error = error
        proc.state = ProcessState.ERRORED
    return proc
