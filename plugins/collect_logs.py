"""Плагин: сбор шаблонов логов из исходного кода сервиса."""

from __future__ import annotations

from typing import Any, Dict

from logscan import collect_service_logs, describe_log_types
from plugins.base import Plugin, PluginContext, PluginParam


class CollectLogsPlugin(Plugin):
    """Сканирует исходники сервиса и пишет ``knowledge/<service>/<service>_logs.md``."""

    name = "collect_logs"
    title = "Собрать логи из кода сервиса"
    description = (
        "Ищет вызовы логирования в исходниках (файл или каталог) и сохраняет "
        "шаблоны в knowledge/<service>/<service>_logs.md. Ручной файл manual.md "
        "создаётся один раз и не перезаписывается."
    )
    category = "knowledge"
    params = [
        PluginParam(
            name="service_name",
            label="Имя сервиса",
            type="str",
            required=True,
            help="Например, sAuth — папка knowledge/sAuth/",
        ),
        PluginParam(
            name="source_path",
            label="Путь к исходникам",
            type="str",
            required=True,
            help="Файл .py или каталог с исходниками сервиса",
        ),
        PluginParam(
            name="logging_type",
            label="Тип логирования",
            type="select",
            default="python_logging",
            required=True,
            options=[
                {"value": item["name"], "label": item["title"]}
                for item in describe_log_types()
            ],
            help="Определяет, какие вызовы считать логами",
        ),
    ]

    @classmethod
    def lock_key_for(cls, params: Dict[str, Any]) -> str:
        return f"collect_logs:{params.get('service_name', '')}"

    def run(
        self,
        ctx: PluginContext,
        params: Dict[str, Any],
        progress,
    ) -> dict:
        return collect_service_logs(
            service=str(params["service_name"]),
            source_path=str(params["source_path"]),
            logging_type=str(params["logging_type"]),
            knowledge_dir=ctx.knowledge_dir,
            progress=lambda frac, msg: progress(frac * 100.0, msg),
        )
