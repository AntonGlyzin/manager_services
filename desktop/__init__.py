"""Оконный (desktop) режим manager_services на pywebview.

Пакет не импортирует GUI-библиотеку на уровне модуля: pywebview и системный
webview подключаются лениво только при запуске окна. Поэтому служба ОС,
Docker и headless-режим продолжают работать без GTK/Qt/WebView2-зависимостей.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"
