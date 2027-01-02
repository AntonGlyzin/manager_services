"""Чтение хвоста текстовых логов процессов."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Deque


def read_log_tail(path: Path, lines: int = 80) -> str:
    """Вернуть последние ``lines`` строк текстового файла (или пустую строку)."""
    try:
        if not path.exists():
            return ""
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            tail: Deque[str] = deque(fh, maxlen=max(1, min(int(lines), 1000)))
        return "".join(tail).replace("\x00", "")
    except OSError:
        return ""
