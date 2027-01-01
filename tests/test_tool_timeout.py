"""Тесты таймаутов и изоляции вызовов AI-инструментов."""

from __future__ import annotations

import asyncio
import importlib.util
import time
from types import SimpleNamespace

from ai.agent import run_agent
from ai.llm import ChatResult
from ai.tools.base import AgentTool, ToolContext, _dumps


class _FakeConfig:
    llm_total_timeout = 0.0
    tool_call_timeout = 0.05
    llm_max_prompt_tokens = 0


class _SequenceLLM:
    def __init__(self, outcomes, config=None):
        self.config = config if config is not None else _FakeConfig()
        self.outcomes = list(outcomes)

    async def chat(self, messages, tools=None, *, meta=None):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _incident() -> dict:
    return {
        "id": 1,
        "service": "svc_test",
        "summary": "test",
        "created_at": "2027-01-01T00:00:00",
    }


def _tool_ctx(tmp_path) -> ToolContext:
    return ToolContext(
        session=None,  # type: ignore[arg-type]
        logs_dir=tmp_path,
        rag=None,
        allow_restart=False,
        incident_id=1,
    )


def test_async_tool_call_timeout_returns_error_to_llm(tmp_path):
    class SlowAsyncTool(AgentTool):
        name = "slow_async"
        description = "hangs on await"
        parameters = {"type": "object", "properties": {}, "required": []}

        async def run(self) -> str:
            await asyncio.sleep(10)
            return _dumps({"ok": True})

    tools = {"slow_async": SlowAsyncTool(_tool_ctx(tmp_path))}
    llm = _SequenceLLM(
        [
            ChatResult("", [{"id": "c1", "name": "slow_async", "arguments": "{}"}], 1, 1, 2),
            ChatResult("ROOT CAUSE: x\nRECOMMENDATION: y", [], 1, 1, 2),
        ]
    )

    async def _run():
        return await run_agent(_incident(), llm, tools)

    started = time.monotonic()
    result = asyncio.run(_run())
    elapsed = time.monotonic() - started
    assert elapsed < 3.0
    assert result.finished is True
    assert result.root_cause == "x"
    previews = [entry.get("result_preview", "") for entry in result.trace]
    assert any("timed out" in p for p in previews)


def _load_temp_tool(tmp_path, name: str, source: str):
    import sys

    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    mod_name = f"_tmp_{name}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module, path


def test_isolated_tool_runs_in_process_and_returns_result(tmp_path):
    module, _path = _load_temp_tool(
        tmp_path,
        "ok_tool",
        "from ai.tools.base import AgentTool, _dumps\n"
        "class OkTool(AgentTool):\n"
        "    name = 'ok_isolated'\n"
        "    description = 'ok'\n"
        "    isolation = 'process'\n"
        "    parameters = {'type': 'object', 'properties': {'value': {'type': 'string'}}, 'required': []}\n"
        "    async def run(self, value='x'):\n"
        "        return _dumps({'ok': True, 'value': value, 'has_session': self.ctx.session is not None})\n",
    )
    tool = module.OkTool(_tool_ctx(tmp_path))
    llm = _SequenceLLM(
        [
            ChatResult(
                "",
                [{"id": "c1", "name": "ok_isolated", "arguments": '{"value": "hi"}'}],
                1,
                1,
                2,
            ),
            ChatResult("ROOT CAUSE: r\nRECOMMENDATION: f", [], 1, 1, 2),
        ],
        config=SimpleNamespace(
            llm_total_timeout=0.0, tool_call_timeout=10.0, llm_max_prompt_tokens=0
        ),
    )

    async def _run():
        return await run_agent(_incident(), llm, {"ok_isolated": tool})

    result = asyncio.run(_run())
    assert result.finished is True
    previews = "\n".join(str(e.get("result_preview", "")) for e in result.trace)
    assert "has_session" in previews and "true" in previews and "hi" in previews


def test_isolated_sync_blocking_tool_is_killed_on_timeout(tmp_path):
    module, _path = _load_temp_tool(
        tmp_path,
        "block_tool",
        "import time\n"
        "from ai.tools.base import AgentTool, _dumps\n"
        "class BlockTool(AgentTool):\n"
        "    name = 'block_isolated'\n"
        "    description = 'blocks event loop if in-process'\n"
        "    isolation = 'process'\n"
        "    parameters = {'type': 'object', 'properties': {}, 'required': []}\n"
        "    async def run(self):\n"
        "        time.sleep(30)\n"
        "        return _dumps({'ok': True})\n",
    )
    tool = module.BlockTool(_tool_ctx(tmp_path))
    llm = _SequenceLLM(
        [
            ChatResult("", [{"id": "c1", "name": "block_isolated", "arguments": "{}"}], 1, 1, 2),
            ChatResult("ROOT CAUSE: r\nRECOMMENDATION: f", [], 1, 1, 2),
        ],
        config=SimpleNamespace(
            llm_total_timeout=0.0, tool_call_timeout=1.0, llm_max_prompt_tokens=0
        ),
    )

    async def _run():
        return await run_agent(_incident(), llm, {"block_isolated": tool})

    started = time.monotonic()
    result = asyncio.run(_run())
    elapsed = time.monotonic() - started
    assert elapsed < 5.0
    assert result.finished is True
    previews = [entry.get("result_preview", "") for entry in result.trace]
    assert any("timed out" in p for p in previews)
