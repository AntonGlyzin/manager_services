"""Пишущий поток с ротацией по размеру для raw stdout/stderr PID-запуска.

Используется ``supervisor/sitecustomize.py`` в режиме ``raw_rotate``: сервис
пишет обычный текст, а файл ``logs/<service>.stdio.*.log`` ограничен по
размеру и ротируется (``.1``, ``.2``, ...) без участия менеджера — процесс
переживает перезапуск менеджера и не зависит от открытых им файлов.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Union


class RotatingTextWriter:
    """Текстовый писатель с ротацией по размеру (потокобезопасный)."""

    def __init__(
        self,
        path: Union[str, os.PathLike],
        max_bytes: int = 5 * 1024 * 1024,
        backup_count: int = 2,
        encoding: str = "utf-8",
    ) -> None:
        self.path = Path(path)
        self.max_bytes = max(0, int(max_bytes))
        self.backup_count = max(0, int(backup_count))
        self.encoding = encoding
        self.errors = "replace"
        self._lock = threading.Lock()
        self._fh = None
        self._size = 0
        self._open_new_locked()

    def _open_new_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("wb")
        self._size = 0

    def _rotate_locked(self) -> None:
        if self._fh is not None:
            try:
                self._fh.flush()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._fh.close()
            except Exception:  # noqa: BLE001
                pass
            self._fh = None
        if self.backup_count <= 0:
            self._open_new_locked()
            return
        try:
            for index in range(self.backup_count, 0, -1):
                source = (
                    self.path if index == 1 else Path(f"{self.path}.{index - 1}")
                )
                target = Path(f"{self.path}.{index}")
                try:
                    if target.exists():
                        target.unlink()
                    if source.exists():
                        os.replace(str(source), str(target))
                except OSError:
                    pass
        finally:
            self._open_new_locked()

    def write(self, data) -> int:
        if isinstance(data, bytes):
            raw = data
            length = len(data)
        else:
            text = str(data)
            raw = text.encode(self.encoding, "replace")
            length = len(text)
        if not raw:
            return length
        with self._lock:
            if self._fh is None:
                self._open_new_locked()
            if self.max_bytes > 0 and self._size > 0:
                if self._size + len(raw) > self.max_bytes:
                    self._rotate_locked()
            if self.max_bytes > 0 and len(raw) > self.max_bytes:
                raw = raw[-self.max_bytes :]
            self._fh.write(raw)
            self._size += len(raw)
            try:
                self._fh.flush()
            except Exception:  # noqa: BLE001
                pass
        return length

    def flush(self) -> None:
        with self._lock:
            if self._fh is not None:
                try:
                    self._fh.flush()
                except Exception:  # noqa: BLE001
                    pass

    def close(self) -> None:
        with self._lock:
            if self._fh is not None:
                try:
                    self._fh.close()
                except Exception:  # noqa: BLE001
                    pass
                self._fh = None

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def readable(self) -> bool:
        return False

    @property
    def closed(self) -> bool:
        return self._fh is None
