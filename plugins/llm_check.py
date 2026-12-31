"""Плагин: проверка доступности активной LLM (внешней или локальной)."""

from __future__ import annotations

from typing import Any, Dict

from plugins.base import Plugin, PluginContext


class LlmCheckPlugin(Plugin):
    """Проверяет, отвечает ли LLM-шлюз, и показывает активные параметры."""

    name = "llm_check"
    title = "Проверить доступность LLM"
    description = (
        "Показывает активного провайдера (внешний OpenCode Go или локальный "
        "llama-server), модель и результат быстрой проверки доступности."
    )
    category = "llm"
    params = []

    def run(self, ctx: PluginContext, params: Dict[str, Any], progress) -> dict:
        from ai.config import AiConfig
        from ai.llm import probe_llm

        progress(10.0, "Читаю настройки LLM…")
        config = AiConfig()
        progress(40.0, f"Проверяю {config.llm_base_url}…")
        available = probe_llm(config, timeout=5.0, force=True)
        progress(100.0, "Готово")
        return {
            "provider": config.llm_provider,
            "base_url": config.llm_base_url,
            "model": config.llm_model,
            "api_key_set": bool(config.llm_api_key),
            "available": available,
        }
