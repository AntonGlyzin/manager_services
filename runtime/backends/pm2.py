"""Бэкенд pm2: получение ``pm2 jlist`` и действия start/stop/restart."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from typing import Dict, List

from ..platform import CREATE_NO_WINDOW
from .base import ProcessBackend


class Pm2Backend(ProcessBackend):
    """Адаптер над CLI pm2 с кэшем ``jlist`` на пару секунд."""

    name = "pm2"

    def __init__(self) -> None:
        self._cache_ts = 0.0
        self._cache_items: List[dict] = []
        self._cache_lock = threading.Lock()

    def available(self) -> bool:
        return shutil.which("pm2") is not None

    def run(self, args: List[str], timeout: float = 8.0) -> subprocess.CompletedProcess:
        """Выполнить команду pm2 без shell-склейки (список аргументов).

        На Windows ``pm2`` — это ``pm2.cmd``: запускаем его через ``cmd.exe /d /s /c``
        списком, без конкатенации пользовательских строк. Аргументы во всех вызовах —
        константы (``jlist``, ``start ai_worker`` и т.п.).
        """
        pm2_path = shutil.which("pm2")
        if not pm2_path:
            raise FileNotFoundError("pm2 не найден в PATH")
        if os.name == "nt":
            comspec = os.environ.get("COMSPEC", "cmd.exe")
            cmd: List[str] = [comspec, "/d", "/s", "/c", pm2_path, *args]
        else:
            cmd = [pm2_path, *args]
        return subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )

    def invalidate_cache(self) -> None:
        with self._cache_lock:
            self._cache_ts = 0.0
            self._cache_items = []

    def list_processes(self, max_age: float = 2.0) -> List[dict]:
        """Список процессов pm2 в нормализованном виде (пусто, если pm2 нет)."""
        if not self.available():
            return []
        now = time.monotonic()
        with self._cache_lock:
            if self._cache_ts and now - self._cache_ts < max_age:
                return list(self._cache_items)
        try:
            proc = self.run(["jlist"], timeout=6.0)
        except Exception:  # noqa: BLE001 — pm2 может отсутствовать/зависнуть
            return []
        raw = (proc.stdout or "").strip()
        start = raw.find("[")
        if start < 0:
            return []
        try:
            items = json.loads(raw[start:])
        except json.JSONDecodeError:
            return []
        result: List[dict] = []
        now_ms = time.time() * 1000
        for item in items:
            env = item.get("pm2_env") or {}
            monit = item.get("monit") or {}
            uptime_ms = env.get("pm_uptime") or 0
            uptime_s = max(0.0, (now_ms - uptime_ms) / 1000.0) if uptime_ms else 0.0
            result.append(
                {
                    "name": env.get("name") or item.get("name") or "?",
                    "source": "pm2",
                    "status": env.get("status") or "unknown",
                    "pid": item.get("pid"),
                    "cpu": monit.get("cpu"),
                    "memory": monit.get("memory"),
                    "restarts": env.get("restart_time", 0),
                    "uptime_seconds": round(uptime_s, 1),
                    "script": env.get("pm_exec_path"),
                    "out_log": env.get("pm_out_log_path"),
                    "err_log": env.get("pm_err_log_path"),
                }
            )
        with self._cache_lock:
            self._cache_ts = time.monotonic()
            self._cache_items = result
        return result

    def by_name(self) -> Dict[str, dict]:
        """Процессы pm2 по имени."""
        return {p["name"]: p for p in self.list_processes()}

    def action(self, args: List[str], name: str) -> dict:
        """Выполнить действие pm2 (``start``/``stop``/``restart``) над процессом."""
        self.invalidate_cache()
        try:
            proc = self.run(args)
            ok = proc.returncode == 0
            detail = (proc.stderr or proc.stdout or "").strip()[:500]
        except Exception as exc:  # noqa: BLE001
            ok = False
            detail = f"{type(exc).__name__}: {exc}"
        finally:
            self.invalidate_cache()
        return {
            "name": name,
            "title": f"pm2: {name}",
            "source": "pm2",
            "status": "online" if ok else "errored",
            "ok": ok,
            "method": "pm2",
            "detail": detail,
        }


_default_backend = Pm2Backend()


def pm2_processes(max_age: float = 2.0) -> List[dict]:
    """Совместимый фасад: список процессов pm2 через бэкенд по умолчанию."""
    return _default_backend.list_processes(max_age=max_age)


def invalidate_pm2_cache() -> None:
    """Сбросить кэш pm2 (совместимый фасад)."""
    _default_backend.invalidate_cache()
