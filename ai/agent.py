"""Агентный цикл: LLM решает, Python исполняет.

Ручной цикл с предохранителем ``max_steps``: на каждом шаге спрашиваем LLM;
если она вернула tool_call — выполняем инструмент (whitelist) и возвращаем
результат; если финальный ответ — заканчиваем и парсим отчёт.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .llm import ChatModel
from .prompts import (
    DEFAULT_INCIDENT_PROMPT,
    DEFAULT_SYSTEM_PROMPT,
    get_incident_prompt,
    get_system_prompt,
    get_tool_language,
    render_incident_prompt,
    render_system_prompt,
)
from .tools import AgentTool

# Исторические имена (для совместимости с импортами/тестами).
SYSTEM_PROMPT = DEFAULT_SYSTEM_PROMPT
_INCIDENT_PROMPT = DEFAULT_INCIDENT_PROMPT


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


def estimate_messages_tokens(messages: list[dict]) -> int:
    """Грубая оценка размера контекста в токенах (≈4 символа на токен)."""
    chars = 0
    for message in messages:
        content = message.get("content")
        if content:
            chars += len(str(content))
        if message.get("tool_calls"):
            chars += len(json.dumps(message["tool_calls"], ensure_ascii=False, default=str))
        chars += 20  # накладные расходы на роль/разметку
    return chars // 4


async def _run_isolated_tool(
    tool: AgentTool,
    tool_file: str,
    name: str,
    kwargs: dict,
    timeout: Optional[float],
) -> str:
    """Запустить инструмент в отдельном процессе с жёстким таймаутом (kill)."""
    from app_paths import APP_DIR, is_frozen

    fd, result_path = tempfile.mkstemp(prefix="ai_tool_", suffix=".txt")
    os.close(fd)
    payload = {
        "tool_file": tool_file,
        "tool_name": name,
        "kwargs": kwargs,
        "result_file": result_path,
        "context": {
            "logs_dir": str(getattr(tool.ctx, "logs_dir", "")),
            "allow_restart": bool(getattr(tool.ctx, "allow_restart", False)),
            "incident_id": getattr(tool.ctx, "incident_id", None),
        },
    }
    cmd = (
        [sys.executable, "--tool-runner"]
        if is_frozen()
        else [sys.executable, "-m", "ai.tool_runner"]
    )
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYINSTALLER_SUPPRESS_SPLASH_SCREEN", "1")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(APP_DIR) + (os.pathsep + existing if existing else "")
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(APP_DIR),
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        if timeout and timeout > 0:
            stdout, stderr = await asyncio.wait_for(proc.communicate(data), timeout=timeout)
        else:
            stdout, stderr = await proc.communicate(data)
        if proc.returncode != 0:
            detail = (stderr or stdout or b"").decode("utf-8", errors="replace").strip()
            detail = detail.splitlines()[-1] if detail else f"exit code {proc.returncode}"
            raise RuntimeError(f"isolated tool failed: {detail[:300]}")
        try:
            return Path(result_path).read_text(encoding="utf-8")
        except OSError as exc:
            raise RuntimeError(f"isolated tool returned no result: {exc}") from exc
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
        raise
    finally:
        try:
            os.unlink(result_path)
        except OSError:
            pass


async def _call_tool(
    tool: AgentTool,
    name: str,
    kwargs: dict,
    timeout: Optional[float],
) -> str:
    """Вызвать инструмент с таймаутом; внешние — в изолированном процессе."""
    if getattr(tool, "isolation", "inprocess") == "process":
        tool_file = getattr(type(tool), "_tool_file", None)
        if not tool_file:
            try:
                tool_file = inspect.getsourcefile(type(tool))
            except TypeError:
                tool_file = None
        if tool_file:
            return await _run_isolated_tool(tool, tool_file, name, kwargs, timeout)
    coro = tool.run(**kwargs)
    if timeout and timeout > 0:
        return await asyncio.wait_for(coro, timeout=timeout)
    return await coro


def _tool_enabled(tool: AgentTool) -> bool:
    """Доступен ли инструмент в контексте (учитывает ``enabled(ctx)``)."""
    try:
        return bool(type(tool).enabled(getattr(tool, "ctx", None)))
    except Exception:  # noqa: BLE001 — сломанный enabled не должен ронять цикл
        return True


async def run_agent(
    incident: dict,
    llm: ChatModel,
    tools: dict[str, AgentTool],
    max_steps: int = 6,
    *,
    system_prompt: Optional[str] = None,
    incident_prompt: Optional[str] = None,
    tool_language: Optional[str] = None,
) -> AgentResult:
    """Выполнить агентный цикл для инцидента и вернуть отчёт.

    В модель передаются только включённые инструменты; их актуальный список
    (количество и описания) подставляется в системный промпт. Промпты и язык
    описаний инструментов читаются из настроек (``AGENT_*``), но могут быть
    переданы явно для тестов/встраивания.
    """
    template = system_prompt if system_prompt is not None else get_system_prompt()
    incident_template = (
        incident_prompt if incident_prompt is not None else get_incident_prompt()
    )
    lang = tool_language if tool_language is not None else get_tool_language()
    available = {
        name: tool for name, tool in tools.items() if _tool_enabled(tool)
    }
    messages: list[dict] = [
        {
            "role": "system",
            "content": render_system_prompt(template, available, lang),
        },
        {
            "role": "user",
            "content": render_incident_prompt(incident_template, incident),
        },
    ]
    schemas = [t.schema(lang) for t in available.values()]
    tokens = 0
    trace: list[dict] = []
    config = getattr(llm, "config", None)
    total_timeout = float(getattr(config, "llm_total_timeout", 0) or 0)
    tool_timeout = float(getattr(config, "tool_call_timeout", 0) or 0)
    max_prompt_tokens = int(getattr(config, "llm_max_prompt_tokens", 0) or 0)
    started = time.monotonic()

    for step in range(1, max_steps + 1):
        if total_timeout > 0 and time.monotonic() - started > total_timeout:
            return AgentResult(
                report="",
                steps=step - 1,
                tokens_used=tokens,
                trace=trace,
                finished=False,
                root_cause=None,
                recommendation=(
                    f"Превышен общий таймаут агента ({total_timeout:.0f} с)."
                ),
            )
        if max_prompt_tokens > 0 and estimate_messages_tokens(messages) > max_prompt_tokens:
            return AgentResult(
                report="",
                steps=step - 1,
                tokens_used=tokens,
                trace=trace,
                finished=False,
                root_cause=None,
                recommendation=(
                    f"Превышен бюджет контекста ({max_prompt_tokens} токенов)."
                ),
            )
        res = await llm.chat(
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
            tool = available.get(name)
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
                    timeout = tool_timeout
                    if total_timeout > 0:
                        remaining = total_timeout - (time.monotonic() - started)
                        if remaining <= 0:
                            return AgentResult(
                                report="",
                                steps=step,
                                tokens_used=tokens,
                                trace=trace,
                                finished=False,
                                root_cause=None,
                                recommendation=(
                                    f"Превышен общий таймаут агента ({total_timeout:.0f} с)."
                                ),
                            )
                        timeout = remaining if timeout <= 0 else min(timeout, remaining)
                    content = await _call_tool(tool, name, kwargs, timeout or None)
                except asyncio.TimeoutError:
                    content = json.dumps(
                        {
                            "error": (
                                f"tool '{name}' timed out after "
                                f"{timeout:.1f}s"
                            )
                        },
                        ensure_ascii=False,
                    )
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
