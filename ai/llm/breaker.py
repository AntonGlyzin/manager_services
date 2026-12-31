"""Потокобезопасный circuit breaker для вызовов LLM."""

from __future__ import annotations

import threading
import time

from .types import LlmUnavailable


class CircuitBreaker:
    """Предохранитель: N ошибок подряд → пауза на cooldown.

    После истечения ``cooldown`` следующий вызов пропускается (half-open):
    успех закрывает breaker, ошибка снова открывает его на ``cooldown``.
    """

    def __init__(self, threshold: int, cooldown: float):
        self.threshold = max(1, int(threshold))
        self.cooldown = float(cooldown)
        self._lock = threading.Lock()
        self.failures = 0
        self.opened_until = 0.0

    def check(self) -> None:
        with self._lock:
            if self.opened_until and time.monotonic() < self.opened_until:
                remaining = self.opened_until - time.monotonic()
                raise LlmUnavailable(
                    f"circuit breaker is open ({remaining:.0f}s left)"
                )

    def success(self) -> None:
        with self._lock:
            self.failures = 0
            self.opened_until = 0.0

    def failure(self) -> None:
        with self._lock:
            self.failures += 1
            if self.failures >= self.threshold:
                self.opened_until = time.monotonic() + self.cooldown

    def snapshot(self) -> dict:
        """Состояние breaker для диагностики."""
        with self._lock:
            now = time.monotonic()
            if self.opened_until > now:
                state = "open"
            elif self.opened_until:
                state = "half-open"
            else:
                state = "closed"
            return {
                "state": state,
                "failures": self.failures,
                "cooldown_left": max(0.0, self.opened_until - now),
            }


# Историческое имя (используется тестами/старым кодом).
_CircuitBreaker = CircuitBreaker
