"""Один экземпляр desktop-окна: файловая блокировка и IPC-активация.

Повторный запуск desktop-режима не создаёт второе окно: он находит уже
работающий экземпляр по файлу с портом локального IPC и просит его показать
окно (свернуть/восстановить/активировать), после чего завершается.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger("desktop.instance")


class InstanceLock:
    """Кросс-платформенная неблокирующая эксклюзивная блокировка файла."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._fh = None

    def acquire(self) -> bool:
        """Попытаться взять блокировку; False — уже занята другим процессом."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                if fh.read(1) == b"":
                    fh.write(b"1")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                fh.close()
            except OSError:
                pass
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        """Освободить блокировку (файл на диске остаётся)."""
        fh = self._fh
        self._fh = None
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                fh.close()
            except OSError:
                pass

    def __enter__(self) -> "InstanceLock":
        if not self.acquire():
            raise RuntimeError("экземпляр desktop-режима уже запущен")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class ActivationServer:
    """Локальный TCP-сервер, принимающий команду ``activate`` от второго запуска."""

    def __init__(self, on_activate: Callable[[], None]) -> None:
        self._on_activate = on_activate
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name != "nt":
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self._sock.settimeout(0.4)
        self.port = int(self._sock.getsockname()[1])

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._serve,
            name="desktop-activation",
            daemon=True,
        )
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    conn.settimeout(1.0)
                    data = conn.recv(64)
                except OSError:
                    continue
                if data.strip() != b"activate":
                    try:
                        conn.sendall(b"?\n")
                    except OSError:
                        pass
                    continue
                try:
                    conn.sendall(b"ok\n")
                except OSError:
                    pass
                try:
                    self._on_activate()
                except Exception:  # noqa: BLE001 — активация не должна ронять IPC
                    logger.exception("Не удалось активировать окно")

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        thread = self._thread
        if thread is not None:
            thread.join(1.0)
        self._thread = None


def write_instance_info(path: Path, port: int) -> None:
    """Атомарно записать порт IPC-сервера текущего экземпляра."""
    target = Path(path)
    tmp = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(
            json.dumps({"pid": os.getpid(), "port": int(port)}) + "\n",
            encoding="utf-8",
        )
        os.replace(str(tmp), str(target))
    except OSError as exc:
        logger.warning("Не удалось записать %s: %s", target, exc)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def read_instance_port(path: Path) -> Optional[int]:
    """Прочитать порт IPC из файла экземпляра (None, если файла нет/битый)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        port = int(data.get("port"))
    except Exception:  # noqa: BLE001
        return None
    if 1 <= port <= 65535:
        return port
    return None


def remove_instance_info(path: Path, port: Optional[int] = None) -> None:
    """Удалить файл экземпляра (если port задан — только свой порт)."""
    target = Path(path)
    if port is not None:
        current = read_instance_port(target)
        if current is not None and current != int(port):
            return
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass


def activate_existing(
    path: Path,
    *,
    timeout: float = 8.0,
    interval: float = 0.2,
) -> bool:
    """Попросить уже запущенный экземпляр активировать окно."""
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        port = read_instance_port(path)
        if port is not None:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1.0) as conn:
                    conn.settimeout(1.0)
                    conn.sendall(b"activate\n")
                    reply = conn.recv(16)
                    if reply.strip() == b"ok":
                        return True
            except OSError:
                pass
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(max(0.05, float(interval)), remaining))


__all__ = [
    "ActivationServer",
    "InstanceLock",
    "activate_existing",
    "read_instance_port",
    "remove_instance_info",
    "write_instance_info",
]
