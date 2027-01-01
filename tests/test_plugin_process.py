"""Тесты выполнения тяжёлых плагинов в отдельном plugin_worker."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from application.plugin_process import PluginProcessExecutor
from application.plugin_runner import PluginRunner
from domain.errors import ValidationError
from plugins import discover_plugins, get_plugin_class
from plugins.base import Plugin

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _SyncJobManager:
    def __init__(self) -> None:
        self.submitted: list[dict] = []

    def submit(self, kind, title, func, *, lock_key=None):
        result = func(lambda percent, message: None)
        job = {
            "id": "job-1",
            "kind": kind,
            "title": title,
            "lock_key": lock_key,
            "status": "done",
            "result": result,
        }
        self.submitted.append(job)
        return job


class _FakeExecutor:
    def __init__(self, result=None) -> None:
        self.calls: list[tuple] = []
        self.result = result if result is not None else {"ok": True}

    def execute(self, plugin_name, params, progress=None):
        self.calls.append((plugin_name, dict(params)))
        if progress is not None:
            progress(50.0, "half")
        return self.result


def test_plugin_worker_executes_plugin_and_reports_errors(tmp_path):
    suffix = uuid.uuid4().hex[:8]
    plugin_name = f"tmp_worker_echo_{suffix}"
    plugin_path = ROOT / "plugins" / f"tmp_worker_echo_{suffix}.py"
    plugin_path.write_text(
        "import time\n"
        "from plugins.base import Plugin\n"
        "class TmpWorkerEcho(Plugin):\n"
        f"    name = {plugin_name!r}\n"
        "    title = 'tmp worker echo'\n"
        "    execution = 'process'\n"
        "    def run(self, ctx, params, progress):\n"
        "        progress(25.0, 'step1')\n"
        "        if params.get('fail'):\n"
        "            raise ValueError('boom')\n"
        "        time.sleep(0.35)\n"
        "        progress(100.0, 'done')\n"
        "        return {'echo': params.get('text'), 'value': params.get('value')}\n",
        encoding="utf-8",
    )
    port = _free_port()
    out_log = tmp_path / "worker.out.log"
    err_log = tmp_path / "worker.err.log"
    with out_log.open("wb") as out_fh, err_log.open("wb") as err_fh:
        proc = subprocess.Popen(
            [sys.executable, "-m", "application.plugin_worker", "--port", str(port)],
            cwd=str(ROOT),
            stdout=out_fh,
            stderr=err_fh,
        )
    executor = PluginProcessExecutor(base_url=f"http://127.0.0.1:{port}")
    try:
        deadline = time.time() + 30
        while time.time() < deadline and not executor.healthy():
            if proc.poll() is not None:
                break
            time.sleep(0.2)
        assert executor.healthy(), (
            f"worker not healthy: {err_log.read_text(encoding='utf-8', errors='replace')}"
        )

        progress_events: list[tuple[float, str]] = []
        result = executor.execute(
            plugin_name,
            {"text": "hello", "value": 42},
            progress=lambda percent, message: progress_events.append((percent, message)),
        )
        assert result == {"echo": "hello", "value": 42}
        assert any(p >= 25.0 and m == "step1" for p, m in progress_events)

        with pytest.raises(RuntimeError, match="ValueError: boom"):
            executor.execute(plugin_name, {"fail": True})
        # Ошибка плагина не роняет воркер — следующий запуск работает.
        assert executor.healthy()
        assert executor.execute(plugin_name, {"text": "again"}) == {
            "echo": "again",
            "value": None,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
        plugin_path.unlink(missing_ok=True)
        discover_plugins(force=True)


def test_plugin_runner_routes_process_plugins_and_post_hooks(monkeypatch):
    assert get_plugin_class("rag_search").execution == "process"
    assert get_plugin_class("rag_eval").execution == "process"
    assert get_plugin_class("rag_index").execution == "process"
    assert get_plugin_class("rag_search").metadata()["execution"] == "process"
    assert get_plugin_class("llm_check").execution == "thread"

    invalidated: list[bool] = []
    monkeypatch.setattr("rag.cache.invalidate_cache", lambda: invalidated.append(True))

    class FakeManager:
        def __init__(self) -> None:
            self.restart_calls = 0

        def restart_ai_worker(self):
            self.restart_calls += 1
            return {"ok": True, "status": "online"}

    jobs = _SyncJobManager()
    pm = FakeManager()
    executor = _FakeExecutor()
    runner = PluginRunner(jobs, pm, process_executor=executor)
    job = runner.submit_plugin("rag_search", {"query": "q", "top_k": 2, "rerank": False})
    assert job["kind"] == "rag_search"
    assert executor.calls == [("rag_search", {"query": "q", "top_k": 2, "rerank": False})]
    assert invalidated == []
    assert pm.restart_calls == 0

    executor.result = {"chunks": 3, "restart_worker": {"ok": False}}
    job = runner.submit_plugin("rag_index", {})
    assert job["kind"] == "rag_index"
    assert executor.calls[-1][0] == "rag_index"
    assert invalidated == [True]
    assert pm.restart_calls == 1
    assert job["result"]["restart_worker"]["ok"] is True


def test_plugin_runner_rejects_service_execution():
    class ServicePlugin(Plugin):
        name = "tmp_service_plugin"
        title = "tmp"
        execution = "service"

        def run(self, ctx, params, progress):  # pragma: no cover - не должен вызываться
            return {}

    runner = PluginRunner(_SyncJobManager(), None, process_executor=_FakeExecutor())
    with pytest.raises(ValidationError, match="отдельный процесс"):
        runner._submit(ServicePlugin, {})


def test_rag_model_threads_limit(monkeypatch):
    from app_config import get_settings_store
    from rag.runtime import configure_model_threads, resolve_model_threads

    store = get_settings_store()
    monkeypatch.setenv("RAG_CPU_THREADS", "3")
    assert resolve_model_threads() == 3
    assert configure_model_threads() == 3
    assert os.environ["OMP_NUM_THREADS"] == "3"
    monkeypatch.setenv("RAG_CPU_THREADS", "0")
    assert 1 <= resolve_model_threads() <= 4
    monkeypatch.delenv("RAG_CPU_THREADS", raising=False)
    assert store.get("RAG_CPU_THREADS") == "2"
