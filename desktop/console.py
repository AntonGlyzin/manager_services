"""Управление консольным окном Windows в desktop-режиме.

Собранный exe остаётся одним (console=True), чтобы работали CLI и установка
службы. При запуске по умолчанию (без аргументов -> desktop) консоль,
созданную для самого exe, скрываем; если exe запущен из существующей консоли
(cmd/PowerShell), её не трогаем.
"""

from __future__ import annotations

import logging
import os
import sys

logger = logging.getLogger("desktop.console")

SW_HIDE = 0


def hide_console_if_own() -> bool:
    """Скрыть консоль, выделенную только процессам этого exe (Windows)."""
    if sys.platform != "win32":
        return False
    if os.environ.get("MANAGER_DESKTOP_SHOW_CONSOLE", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32.GetConsoleWindow.restype = wintypes.HWND
        kernel32.GetConsoleProcessList.argtypes = [
            ctypes.POINTER(wintypes.DWORD),
            wintypes.DWORD,
        ]
        kernel32.GetConsoleProcessList.restype = wintypes.DWORD

        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return False
        # PyInstaller onefile запускает parent+child одного exe: при двойном клике
        # в консоли ровно эти 2 процесса. Если exe вызван из cmd/PowerShell,
        # к ним добавляется оболочка (>=3) — чужую консоль не скрываем.
        buffer = (wintypes.DWORD * 8)()
        count = int(kernel32.GetConsoleProcessList(buffer, 8))
        if count <= 0 or count > 2:
            return False
        user32.ShowWindow(hwnd, SW_HIDE)
        return True
    except Exception as exc:  # noqa: BLE001 — косметика, не должна мешать запуску
        logger.debug("Не удалось скрыть консоль: %s", exc)
        return False


__all__ = ["SW_HIDE", "hide_console_if_own"]
