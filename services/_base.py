"""Общий каркас для демо-сервисов.

Сервисы намеренно пишут PLAIN-TEXT в консоль — как это делают реальные
продакшн-сервисы. Структурированный JSON добавляется позже модулем
``supervisor/sitecustomize.py``, который оборачивает stdout/stderr каждого
процесса.

Здесь нет ничего про JSON — так сохраняется обещание «не менять код сервисов»:
реальный сервис можно просто скопировать как есть, и он всё равно обернётся.
"""

from __future__ import annotations

import os
import random
import sys
import time

SERVICE = os.environ.get("SERVICE_NAME", "unknown")


def emit(level: str, message: str) -> None:
    """Записать одну plain-text строку лога в stdout, как реальный сервис."""
    sys.stdout.write(f"{level:<8} {message}\n")
    sys.stdout.flush()


def emit_err(level: str, message: str) -> None:
    """Записать одну plain-text строку лога в stderr."""
    sys.stderr.write(f"{level:<8} {message}\n")
    sys.stderr.flush()


def _fields() -> dict:
    """Случайные значения для подстановки в шаблоны логов."""
    return {
        "uid": random.randint(1, 5000),
        "oid": random.randint(10000, 99999),
        "ms": random.randint(20, 4000),
        "host": random.choice(["db-1", "db-2", "cache-1", "gw-1"]),
        "queue": random.randint(0, 500),
    }


def run_forever(
    scenarios,
    *,
    low: float = 1.0,
    high: float = 3.0,
    crash_prob: float = 0.0,
    crash_msg: str = "",
) -> None:
    """Бесконечно выдавать взвешенные строки логов.

    ``scenarios`` — список кортежей ``(вес, уровень, шаблон)``.
    ``crash_prob`` имитирует редкий фатальный сбой (для autorestart в pm2).
    """
    while True:
        weights = [s[0] for s in scenarios]
        _, level, template = random.choices(scenarios, weights=weights, k=1)[0]
        emit(level, template.format(**_fields()))
        if crash_prob and random.random() < crash_prob:
            raise RuntimeError(crash_msg or "simulated crash")
        time.sleep(random.uniform(low, high))
