"""Межпроцессная блокировка файлов RAG-индекса.

``rag.build()`` (AI Worker / веб-плагин) пишет ``chunks.jsonl`` и
``vectors.npy``, а веб-процесс может читать их по mtime-кэшу. Чтобы читатель
не увидел «новые chunks + старые vectors» между двумя ``os.replace``, и запись,
и чтение индекса выполняются под одним файловым локом ``.index.lock``
(``msvcrt`` на Windows, ``fcntl`` на Unix).
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


@contextmanager
def index_lock(index_dir: Path, timeout: float = 120.0) -> Iterator[None]:
    """Эксклюзивная блокировка ``<index_dir>/.index.lock`` (с ожиданием)."""
    directory = Path(index_dir)
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / ".index.lock"
    handle = open(lock_path, "a+b")
    deadline = time.monotonic() + max(0.1, float(timeout))
    locked = False
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"не удалось захватить блокировку {lock_path}")
                    time.sleep(0.05)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                locked = False
        else:
            import fcntl

            while True:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except (BlockingIOError, OSError):
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"не удалось захватить блокировку {lock_path}")
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                locked = False
    finally:
        handle.close()
