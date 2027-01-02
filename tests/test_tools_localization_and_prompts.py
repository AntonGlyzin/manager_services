"""Тесты локализации инструментов, динамического каталога и промптов из настроек."""

from __future__ import annotations

import asyncio
from pathlib import Path

from ai.agent import run_agent
from ai.llm import ChatResult
from ai.prompts import (
    DEFAULT_INCIDENT_PROMPT,
    DEFAULT_SYSTEM_PROMPT,
    get_incident_prompt,
    get_system_prompt,
    render_incident_prompt,
    render_system_prompt,
)
from ai.tools import ToolContext, describe_tools
from ai.tools.base import AgentTool, _dumps


class _CapturingLLM:
    """LLM-заглушка: запоминает запрос и сразу отдаёт финальный отчёт."""

    class _Config:
        llm_total_timeout = 0.0
        tool_call_timeout = 0.0
        llm_max_prompt_tokens = 0

    def __init__(self) -> None:
        self.config = self._Config()
        self.calls: list[dict] = []

    async def chat(self, messages, tools=None, *, meta=None):
        self.calls.append({"messages": messages, "tools": tools, "meta": meta})
        return ChatResult("ROOT CAUSE: x\nRECOMMENDATION: y", [], 1, 1, 2)


def _ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(
        session=None,  # type: ignore[arg-type]
        logs_dir=tmp_path,
        rag=None,
        allow_restart=False,
        incident_id=1,
    )


def _incident() -> dict:
    return {
        "id": 7,
        "service": "svc_test",
        "summary": "boom",
        "created_at": "2027-01-01T00:00:00",
    }


class _CustomEnabledTool(AgentTool):
    name = "custom_check"
    category = "diagnostics"
    description = "Проверить гипотезу"
    description_en = "Check a hypothesis"
    param_descriptions_en = {"value": "Value to check"}
    parameters = {
        "type": "object",
        "properties": {"value": {"type": "string", "description": "Значение"}},
        "required": ["value"],
    }

    async def run(self, value: str = "") -> str:
        return _dumps({"ok": True, "value": value})


class _CustomDisabledTool(AgentTool):
    name = "custom_disabled"
    description = "Недоступный инструмент"
    parameters = {"type": "object", "properties": {}, "required": []}

    @classmethod
    def enabled(cls, ctx=None) -> bool:
        return False

    async def run(self) -> str:
        return _dumps({"ok": True})


def test_builtin_tool_descriptions_and_parameters_are_localized(tmp_path):
    ru = {item["name"]: item for item in describe_tools(_ctx(tmp_path), lang="ru")}
    en = {item["name"]: item for item in describe_tools(_ctx(tmp_path), lang="en")}
    assert ru["get_service_status"]["description"] != en["get_service_status"]["description"]
    assert en["get_service_status"]["description"].startswith("Returns service status")
    assert (
        en["get_recent_logs"]["parameters"]["properties"]["service_name"]["description"]
        == "Service name, e.g. svc_payments"
    )
    assert ru["get_recent_logs"]["parameters"]["properties"]["service_name"]["description"] != (
        en["get_recent_logs"]["parameters"]["properties"]["service_name"]["description"]
    )

    tool = _CustomEnabledTool(_ctx(tmp_path))
    assert tool.schema("en")["function"]["description"] == "Check a hypothesis"
    assert (
        tool.schema("en")["function"]["parameters"]["properties"]["value"]["description"]
        == "Value to check"
    )
    # Без перевода инструмент безопасно откатывается на исходное описание.
    fallback = _CustomDisabledTool(_ctx(tmp_path)).schema("en")["function"]
    assert fallback["description"] == "Недоступный инструмент"


def test_render_system_prompt_lists_count_and_tools_and_appends_catalog(tmp_path):
    tools = {
        "custom_check": _CustomEnabledTool(_ctx(tmp_path)),
    }
    rendered = render_system_prompt("Правила.\n{tools}", tools, lang="en")
    assert "Total tools available: 1" in rendered
    assert "custom_check [diagnostics]: Check a hypothesis" in rendered
    assert "value* (string) — Value to check" in rendered

    # Если пользовательский промпт не содержит {tools}, каталог добавляется сам.
    appended = render_system_prompt("Only custom rules.", tools, lang="ru")
    assert appended.startswith("Only custom rules.")
    assert "Всего доступно инструментов: 1" in appended
    assert "custom_check" in appended

    # Пустой шаблон → промпт по умолчанию.
    default_rendered = render_system_prompt("", tools, lang="ru")
    assert "custom_check" in default_rendered


def test_render_incident_prompt_supports_custom_template_and_defaults():
    assert render_incident_prompt(DEFAULT_INCIDENT_PROMPT, _incident()).startswith(
        "ИНЦИДЕНТ #7"
    )
    custom = render_incident_prompt("Incident {id} on {service}: {summary}", _incident())
    assert custom == "Incident 7 on svc_test: boom"
    assert render_incident_prompt("", _incident()) == render_incident_prompt(
        DEFAULT_INCIDENT_PROMPT, _incident()
    )


def test_get_prompts_from_settings_with_empty_fallback(monkeypatch):
    values = {"AGENT_SYSTEM_PROMPT": "My prompt {tools}", "AGENT_INCIDENT_PROMPT": "INC {id}"}
    monkeypatch.setattr(
        "ai.prompts.get_setting",
        lambda key, default=None: values.get(key, default),
    )
    assert get_system_prompt() == "My prompt {tools}"
    assert get_incident_prompt() == "INC {id}"

    values["AGENT_SYSTEM_PROMPT"] = "   "
    values["AGENT_INCIDENT_PROMPT"] = ""
    assert get_system_prompt() == DEFAULT_SYSTEM_PROMPT
    assert get_incident_prompt() == DEFAULT_INCIDENT_PROMPT


def test_run_agent_custom_prompt_and_only_enabled_tools_visible(tmp_path):
    tools = {
        "custom_check": _CustomEnabledTool(_ctx(tmp_path)),
        "custom_disabled": _CustomDisabledTool(_ctx(tmp_path)),
    }
    llm = _CapturingLLM()

    async def _run():
        return await run_agent(
            _incident(),
            llm,
            tools,
            system_prompt="CUSTOM PROMPT\n{tools}",
            incident_prompt="INC {id} {service}",
            tool_language="en",
        )

    result = asyncio.run(_run())
    assert result.finished is True
    assert len(llm.calls) == 1
    sent_messages = llm.calls[0]["messages"]
    assert sent_messages[0]["role"] == "system"
    system = sent_messages[0]["content"]
    assert system.startswith("CUSTOM PROMPT")
    assert "Total tools available: 1" in system
    assert "custom_check" in system
    assert "custom_disabled" not in system
    assert sent_messages[1]["content"] == "INC 7 svc_test"
    schemas = llm.calls[0]["tools"]
    assert [s["function"]["name"] for s in schemas] == ["custom_check"]
    assert schemas[0]["function"]["description"] == "Check a hypothesis"
    assert (
        schemas[0]["function"]["parameters"]["properties"]["value"]["description"]
        == "Value to check"
    )
