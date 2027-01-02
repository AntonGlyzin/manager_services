"""Сборка системного/пользовательского промпта агента из настроек.

Системный промпт редактируется на ``/settings`` (``AGENT_SYSTEM_PROMPT``) и
может быть переписан на другом языке. Список доступных инструментов и их
количество подставляются динамически: ``{tools}`` и ``{tool_count}``. Если в
пользовательском промпте нет ``{tools}``, каталог инструментов добавляется в
конец автоматически — модель всегда знает, сколько и каких инструментов ей
доступно.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional

from app_config import get_setting
from settings.prompt_defaults import DEFAULT_INCIDENT_PROMPT, DEFAULT_SYSTEM_PROMPT

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def get_system_prompt() -> str:
    """Системный промпт из настроек (пустое значение → значение по умолчанию)."""
    raw = get_setting("AGENT_SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT)
    return raw.strip() if raw and raw.strip() else DEFAULT_SYSTEM_PROMPT


def get_incident_prompt() -> str:
    """Промпт пользовательского сообщения с инцидентом (из настроек)."""
    raw = get_setting("AGENT_INCIDENT_PROMPT", DEFAULT_INCIDENT_PROMPT)
    return raw.strip() if raw and raw.strip() else DEFAULT_INCIDENT_PROMPT


def get_tool_language() -> str:
    """Язык описаний инструментов для LLM: ``ru`` или ``en``."""
    raw = str(get_setting("AGENT_TOOL_LANGUAGE", "ru") or "ru").strip().lower()
    return "en" if raw.startswith("en") else "ru"


def _substitute(template: str, values: Mapping[str, Any]) -> str:
    """Безопасно подставить ``{name}``; неизвестные плейсхолдеры оставить как есть."""
    def repl(match: re.Match) -> str:
        key = match.group(1)
        if key in values:
            return str(values[key])
        return match.group(0)

    return _PLACEHOLDER_RE.sub(repl, template)


def format_tools_catalog(tools: Mapping[str, Any], lang: str = "ru") -> str:
    """Человекочитаемый каталог реально доступных LLM инструментов."""
    en = str(lang).lower().startswith("en")
    header = (
        f"Total tools available: {len(tools)}"
        if en
        else f"Всего доступно инструментов: {len(tools)}"
    )
    lines = [header]
    for name, tool in tools.items():
        cls = type(tool)
        if hasattr(cls, "localized_description"):
            description = cls.localized_description(lang)
        else:
            description = getattr(tool, "description", "") or ""
        if hasattr(cls, "localized_parameters"):
            parameters = cls.localized_parameters(lang)
        else:
            parameters = getattr(tool, "parameters", {}) or {}
        category = getattr(tool, "category", "") or "general"
        line = f"- {name} [{category}]"
        if description:
            line += f": {description.strip()}"
        props = parameters.get("properties") or {}
        required = set(parameters.get("required") or [])
        if props:
            parts = []
            for pname, prop in props.items():
                ptype = (prop or {}).get("type", "any")
                mark = "*" if pname in required else ""
                pdesc = str((prop or {}).get("description") or "").strip()
                part = f"{pname}{mark} ({ptype})"
                if pdesc:
                    part += f" — {pdesc}"
                parts.append(part)
            label = "parameters" if en else "параметры"
            line += f"; {label}: " + "; ".join(parts)
        lines.append(line)
    return "\n".join(lines)


def render_system_prompt(
    template: Optional[str],
    tools: Mapping[str, Any],
    lang: str = "ru",
) -> str:
    """Подставить каталог инструментов в системный промпт.

    Поддерживаются плейсхолдеры ``{tools}`` (каталог с количеством и
    описаниями) и ``{tool_count}``. Если ``{tools}`` в шаблоне нет, каталог
    добавляется в конец: LLM всегда видит актуальный набор инструментов.
    """
    raw = (template or "").strip()
    if not raw:
        return render_system_prompt(DEFAULT_SYSTEM_PROMPT, tools, lang)
    catalog = format_tools_catalog(tools, lang)
    has_tools_placeholder = "{tools}" in raw
    values = {"tools": catalog, "tool_count": str(len(tools))}
    rendered = _substitute(raw, values).rstrip()
    if not has_tools_placeholder:
        title = "Available tools" if str(lang).lower().startswith("en") else "Доступные инструменты"
        rendered = f"{rendered}\n\n{title}:\n{catalog}"
    return rendered


def render_incident_prompt(template: Optional[str], incident: Mapping[str, Any]) -> str:
    """Подставить поля инцидента в пользовательский промпт."""
    raw = (template or "").strip()
    if not raw:
        raw = DEFAULT_INCIDENT_PROMPT
    values = {key: ("" if value is None else value) for key, value in incident.items()}
    return _substitute(raw, values)


__all__ = [
    "DEFAULT_INCIDENT_PROMPT",
    "DEFAULT_SYSTEM_PROMPT",
    "format_tools_catalog",
    "get_incident_prompt",
    "get_system_prompt",
    "get_tool_language",
    "render_incident_prompt",
    "render_system_prompt",
]
