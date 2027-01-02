"""Сохранение состояния desktop-окна: геометрия, максимизация, последний путь.

Файл состояния лежит рядом с рабочими данными приложения (``data/desktop.json``)
и не должен ломать запуск окна: повреждённый/недоступный файл заменяется
значениями по умолчанию.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

logger = logging.getLogger("desktop.state")

DEFAULT_WIDTH = 1280
DEFAULT_HEIGHT = 840
MIN_WIDTH = 800
MIN_HEIGHT = 560
MAX_SIZE = 10000

DEFAULT_STATE: Dict[str, Any] = {
    "width": DEFAULT_WIDTH,
    "height": DEFAULT_HEIGHT,
    "x": None,
    "y": None,
    "maximized": False,
    "last_path": "/",
}


def _as_int(value: Any) -> Optional[int]:
    """Привести значение к int, отбрасывая bool/строки/NaN-подобное."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_path(value: Any) -> str:
    """Допустить только локальный путь приложения (начинается с одного ``/``)."""
    if not isinstance(value, str):
        return "/"
    path = value.strip()
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    # Убираем управляющие символы, чтобы не портить заголовки/URL.
    if any(ord(ch) < 32 for ch in path):
        return "/"
    return path[:2000] or "/"


def default_state() -> Dict[str, Any]:
    """Вернуть копию состояния по умолчанию."""
    return dict(DEFAULT_STATE)


def normalize_state(raw: Any) -> Dict[str, Any]:
    """Проверить/ограничить загруженное состояние окна."""
    state = default_state()
    if not isinstance(raw, dict):
        return state

    width = _as_int(raw.get("width"))
    if width is not None:
        state["width"] = max(MIN_WIDTH, min(MAX_SIZE, width))
    height = _as_int(raw.get("height"))
    if height is not None:
        state["height"] = max(MIN_HEIGHT, min(MAX_SIZE, height))

    x = _as_int(raw.get("x"))
    y = _as_int(raw.get("y"))
    if x is not None and y is not None and -100000 <= x <= 100000 and -100000 <= y <= 100000:
        state["x"] = x
        state["y"] = y

    state["maximized"] = bool(raw.get("maximized", False))
    state["last_path"] = _safe_path(raw.get("last_path", "/"))
    return state


def load_state(path: Path) -> Dict[str, Any]:
    """Прочитать состояние окна из JSON-файла (без исключений)."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default_state()
    except Exception as exc:  # noqa: BLE001 — битый файл не должен мешать запуску
        logger.warning("Не удалось прочитать состояние окна %s: %s", path, exc)
        return default_state()
    return normalize_state(raw)


def save_state(path: Path, state: Dict[str, Any]) -> bool:
    """Атомарно сохранить состояние окна (ошибки только логируются)."""
    target = Path(path)
    data = normalize_state(state)
    tmp = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(str(tmp), str(target))
        return True
    except Exception as exc:  # noqa: BLE001 — закрытие окна не должно падать
        logger.warning("Не удалось сохранить состояние окна %s: %s", target, exc)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def relative_path(url: Optional[str], base_url: Optional[str]) -> Optional[str]:
    """Вернуть локальный путь (path?query#fragment), если URL того же origin."""
    if not url or not base_url:
        return None
    try:
        current = urlsplit(url)
        base = urlsplit(base_url)
    except ValueError:
        return None
    if not current.scheme.startswith("http") or current.netloc != base.netloc:
        return None
    path = current.path or "/"
    result = path
    if current.query:
        result += "?" + current.query
    if current.fragment:
        result += "#" + current.fragment
    return _safe_path(result)


class WindowStateStore:
    """Загрузка/сохранение состояния окна по фиксированному пути."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> Dict[str, Any]:
        return load_state(self.path)

    def save(self, state: Dict[str, Any]) -> bool:
        return save_state(self.path, state)


__all__ = [
    "DEFAULT_HEIGHT",
    "DEFAULT_STATE",
    "DEFAULT_WIDTH",
    "MIN_HEIGHT",
    "MIN_WIDTH",
    "WindowStateStore",
    "default_state",
    "load_state",
    "normalize_state",
    "relative_path",
    "save_state",
]
