"""Тесты инструкций и примеров для пользовательских плагинов/инструментов."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

from ai.tools import AgentTool, describe_tools
from plugins import Plugin, discover_plugins, list_plugins

ROOT = Path(__file__).resolve().parent.parent


def test_user_docs_and_examples_exist_and_are_not_autoloaded():
    for rel in (
        "plugins/README.md",
        "plugins/_example_plugin.py",
        "ai_tools/README.md",
        "ai_tools/_example_tool.py",
    ):
        path = ROOT / rel
        assert path.is_file(), rel
        assert path.read_text(encoding="utf-8").strip(), rel

    discover_plugins(force=True)
    plugin_names = {p["name"] for p in list_plugins()}
    assert "example_echo" not in plugin_names
    tool_names = {t["name"] for t in describe_tools()}
    assert "example_service_count" not in tool_names


def test_example_plugin_class_is_valid():
    path = ROOT / "plugins" / "_example_plugin.py"
    spec = importlib.util.spec_from_file_location("_example_plugin_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    plugin_cls = module.ExampleEchoPlugin
    assert issubclass(plugin_cls, Plugin)
    assert plugin_cls.name == "example_echo"
    assert plugin_cls.coerce_params({"text": "hi", "repeat": "2"}) == {
        "text": "hi",
        "repeat": 2,
    }
    progress: list[tuple[float, str]] = []
    result = plugin_cls().run(
        SimpleNamespace(root=ROOT),  # type: ignore[arg-type]
        {"text": "hi", "repeat": 2},
        lambda percent, message: progress.append((percent, message)),
    )
    assert result["text"] == "hi hi"
    assert progress[-1][0] == 100.0


def test_example_tool_class_is_valid():
    path = ROOT / "ai_tools" / "_example_tool.py"
    spec = importlib.util.spec_from_file_location("_example_tool_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tool_cls = module.ExampleServiceCountTool
    assert issubclass(tool_cls, AgentTool)
    assert tool_cls.name == "example_service_count"
    meta = tool_cls.metadata()
    assert meta["name"] == "example_service_count"
    assert meta["parameters"]["type"] == "object"
