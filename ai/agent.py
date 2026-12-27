"""Агентный цикл: LLM решает, Python исполняет (п.7 решения).

Ручной цикл с предохранителем ``max_steps``: на каждом шаге спрашиваем LLM;
если она вернула tool_call — выполняем инструмент (whitelist) и возвращаем
результат; если финальный ответ — заканчиваем и парсим отчёт.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

from .llm import LlmClient
from .tools import Tool

SYSTEM_PROMPT = """Ты — ассистент инженера по надёжности (on-call) сервиса «менеджер сервисов».
Тебе дан инцидент. Найди причину (root cause) и дай рекомендацию (recommendation).

У тебя есть инструменты. ПРАВИЛА:
1. Обязательно собери факты инструментами, прежде чем отвечать:
   a) get_recent_logs(service_name) — свежие логи уровня WARNING/ERROR;
   b) search_similar_incidents(query) — похожие инциденты, шаблоны логов и правила (runbook) из базы знаний;
   c) get_service_status(service_name) и get_restart_history(service_name) — состояние сервиса и перезапуски.
2. Не давай финальный ответ, пока не вызвал search_similar_incidents. Не выдумывай факты и имена хостов — бери их из результатов инструментов.
3. ИИ только рекомендует и не исполняет. Не перезапускай сервисы без явного подтверждения.
4. Финальный ответ оформи строго двумя разделами:
ROOT CAUSE: <кратко причина>
RECOMMENDATION: <что делать инженеру>
5. Пиши кратко, по-русски, только по фактам из инструментов и базы знаний.
"""

_INCIDENT_PROMPT = """ИНЦИДЕНТ #{id}
Сервис: {service}
Сводка: {summary}
Создан: {created_at}

Проанализируй инцидент и выдай ROOT CAUSE и RECOMMENDATION."""


@dataclass
class AgentResult:
    """Итог агентного цикла по одному инциденту."""

    report: str
    steps: int
    tokens_used: int
    trace: list[dict] = field(default_factory=list)
    finished: bool = True
    root_cause: Optional[str] = None
    recommendation: Optional[str] = None


def parse_report(text: str) -> tuple[Optional[str], Optional[str]]:
    """Выделить ROOT CAUSE и RECOMMENDATION из финального ответа модели."""
    root_cause = None
    recommendation = None
    m = re.search(
        r"(?is)\b(?:ROOT\s*CAUSE|ПРИЧИНА)\b\s*[:\-]\s*(.+?)"
        r"(?=\n\s*(?:RECOMMENDATION|РЕКОМЕНДАЦИЯ)\b|\Z)",
        text,
    )
    if m:
        root_cause = m.group(1).strip() or None
    m2 = re.search(r"(?is)\b(?:RECOMMENDATION|РЕКОМЕНДАЦИЯ)\b\s*[:\-]\s*(.+)", text)
    if m2:
        recommendation = m2.group(1).strip() or None
    if not recommendation:
        recommendation = text.strip() or None
    return root_cause, recommendation


async def run_agent(
    incident: dict,
    llm: LlmClient,
    tools: dict[str, Tool],
    max_steps: int = 6,
) -> AgentResult:
    """Выполнить агентный цикл для инцидента и вернуть отчёт."""
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _INCIDENT_PROMPT.format(**incident)},
    ]
    schemas = [t.schema() for t in tools.values()]
    tokens = 0
    trace: list[dict] = []

    for step in range(1, max_steps + 1):
        res = llm.chat(
            messages,
            tools=schemas,
            meta={"incident_id": incident.get("id"), "step": step},
        )
        tokens += res.total_tokens

        assistant: dict = {"role": "assistant", "content": res.content or None}
        if res.tool_calls:
            assistant["tool_calls"] = [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": c["name"], "arguments": c["arguments"]},
                }
                for c in res.tool_calls
            ]
        messages.append(assistant)
        trace.append(
            {
                "step": step,
                "content": res.content or "",
                "tool_calls": [c["name"] for c in res.tool_calls],
            }
        )

        # Нет tool_call — это финальный ответ.
        if not res.tool_calls:
            report = (res.content or "").strip()
            root_cause, recommendation = parse_report(report)
            return AgentResult(
                report=report,
                steps=step,
                tokens_used=tokens,
                trace=trace,
                finished=True,
                root_cause=root_cause,
                recommendation=recommendation,
            )

        # Иначе выполняем каждый запрошенный инструмент (whitelist).
        for call in res.tool_calls:
            name = call["name"]
            tool = tools.get(name)
            if tool is None:
                content = json.dumps(
                    {"error": f"tool '{name}' is not available"}, ensure_ascii=False
                )
            else:
                try:
                    args = json.loads(call["arguments"] or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                    allowed = set(tool.parameters.get("properties", {}).keys())
                    kwargs = {k: v for k, v in args.items() if k in allowed}
                    content = await tool.func(**kwargs)
                except Exception as exc:  # noqa: BLE001
                    # Ошибка инструмента не должна ронять цикл: возвращаем её модели.
                    content = json.dumps(
                        {"error": f"tool '{name}' failed: {exc}"}, ensure_ascii=False
                    )
            messages.append(
                {"role": "tool", "tool_call_id": call["id"], "content": str(content)}
            )
            trace.append(
                {
                    "step": step,
                    "tool": name,
                    "arguments": call["arguments"],
                    "result_preview": str(content)[:200],
                }
            )

    # Предохранитель сработал: за max_steps модель так и не дала ответ.
    return AgentResult(
        report="",
        steps=max_steps,
        tokens_used=tokens,
        trace=trace,
        finished=False,
        root_cause=None,
        recommendation="Агент не пришёл к ответу за отведённое число шагов (max_steps).",
    )
