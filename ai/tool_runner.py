"""Изолированный запуск пользовательского инструмента (``AgentTool``) в отдельном процессе.

Процесс запускается из ``ai.agent`` для инструментов с ``isolation = "process"``:
читает JSON-задание из stdin, пишет результат в файл ``result_file``. Так
зависание или синхронная блокировка в коде пользователя не останавливает
event loop AI Worker: по таймауту процесс принудительно завершается.
"""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import sys
from pathlib import Path
from typing import Any, Dict

from ai.tools.base import AgentTool, ToolContext


def _load_tool_class(tool_file: str, tool_name: str) -> type[AgentTool]:
    """Загрузить модуль инструмента по пути и найти класс с нужным ``name``."""
    path = Path(tool_file)
    mod_name = f"external_ai_tool_isolated_{path.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load tool file: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    for _name, obj in inspect.getmembers(module, inspect.isclass):
        if (
            issubclass(obj, AgentTool)
            and obj is not AgentTool
            and obj.__module__ == module.__name__
            and getattr(obj, "name", "") == tool_name
        ):
            return obj
    raise RuntimeError(f"tool '{tool_name}' not found in {path}")


async def _run(payload: Dict[str, Any]) -> str:
    """Выполнить инструмент с собственным ToolContext и сессией БД."""
    from db.session import SessionLocal
    from rag.runtime import configure_model_threads

    configure_model_threads(import_torch=False)
    tool_cls = _load_tool_class(payload["tool_file"], payload["tool_name"])
    ctx_data = payload.get("context") or {}
    session = SessionLocal()
    try:
        ctx = ToolContext(
            session=session,
            logs_dir=Path(str(ctx_data.get("logs_dir") or ".")),
            rag=None,
            allow_restart=bool(ctx_data.get("allow_restart")),
            incident_id=ctx_data.get("incident_id"),
        )
        tool = tool_cls(ctx)
        result = await tool.run(**(payload.get("kwargs") or {}))
        if isinstance(result, str):
            return result
        return json.dumps(result, ensure_ascii=False, default=str)
    finally:
        try:
            await session.close()
        except Exception:  # noqa: BLE001
            pass


def main(argv=None) -> int:
    """Точка входа CLI/скрытого режима exe: задание из stdin, результат в файл."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    payload: Dict[str, Any] = {}
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        result = asyncio.run(_run(payload))
        result_path = payload.get("result_file")
        if not result_path:
            raise RuntimeError("result_file is not set")
        Path(result_path).write_text(result, encoding="utf-8")
        return 0
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        print(f"[tool_runner] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
