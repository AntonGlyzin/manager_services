"""Пример пользовательского плагина (не загружается, пока файл начинается с «_»).

Чтобы включить: скопируйте файл под именем без ведущего подчёркивания
(например, ``my_plugin.py``) и перезапустите менеджер. Подробнее — README.md
в этой же папке.
"""

from __future__ import annotations

from typing import Any, Dict

from plugins.base import Plugin, PluginContext, PluginParam


class ExampleEchoPlugin(Plugin):
    """Простой плагин: возвращает переданный текст и число повторений."""

    name = "example_echo"
    title = "Пример: эхо"
    description = "Маленький пример плагина: показывает параметры, прогресс и результат."
    category = "general"
    execution = "thread"  # для тяжёлых CPU-задач укажите "process"

    params = [
        PluginParam(
            name="text",
            label="Текст",
            type="str",
            required=True,
            help="Например, hello",
        ),
        PluginParam(
            name="repeat",
            label="Сколько раз повторить",
            type="int",
            default=1,
            help="1–10",
        ),
    ]

    def run(
        self, ctx: PluginContext, params: Dict[str, Any], progress
    ) -> Dict[str, Any]:
        progress(10.0, "Читаю параметры")
        text = str(params.get("text") or "")
        repeat = max(1, min(int(params.get("repeat") or 1), 10))
        progress(50.0, "Собираю результат")
        result_text = " ".join([text] * repeat)
        progress(100.0, "Готово")
        return {
            "text": result_text,
            "repeat": repeat,
            "root": str(ctx.root),
        }
