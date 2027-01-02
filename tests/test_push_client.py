"""Тесты ManagerClient / push-heartbeat / приёма логов / путей."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

from app_paths import APP_DIR, resolve_app_path
from manager_client import (
    ManagerClient,
    process_executable,
    process_memory_mb,
    process_start_time,
)
from settings.schema import DEFAULTS
from settings.store import SettingsStore


def test_manager_client_heartbeat_and_logs_with_fake_transport():
    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        return True, "ok"

    client = ManagerClient(
        "svc_push",
        "http://127.0.0.1:8000/",
        "secret-token",
        transport=transport,
    )
    assert client.send_heartbeat({"queue": 4}) is True
    url, payload, headers = calls[-1]
    assert url == "http://127.0.0.1:8000/api/heartbeat"
    assert payload["service_name"] == "svc_push"
    assert payload["client_version"]
    assert isinstance(payload["threads"], int) and payload["threads"] >= 1
    assert "memory_mb" in payload and payload["queue"] == 4
    assert "peak_memory_mb" in payload and isinstance(payload["peak_memory_mb"], (int, float))
    assert "cpu" in payload and isinstance(payload["cpu"], (int, float))
    assert payload["hostname"]
    assert payload["python_version"]
    assert isinstance(payload["uptime_seconds"], (int, float))
    assert payload["uptime_seconds"] >= 0
    assert isinstance(payload.get("process_start_time"), (int, float))
    assert payload.get("executable")
    assert headers["X-API-Token"] == "secret-token"

    assert client.send_log("error", "boom", stream="stderr") is True
    url, payload, _ = calls[-1]
    assert url == "http://127.0.0.1:8000/api/services/svc_push/logs"
    assert payload["level"] == "ERROR" and payload["stream"] == "stderr"
    assert payload["msg"] == "boom"


def test_manager_client_from_env_and_stderr_redirect(monkeypatch):
    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        return True, "ok"

    monkeypatch.setenv("SERVICE_NAME", "svc_env")
    monkeypatch.setenv("MANAGER_URL", "http://127.0.0.1:9999")
    monkeypatch.setenv("APP_TOKEN", "tok")
    client = ManagerClient.from_env(transport=transport)
    assert client.service_name == "svc_env"
    assert client.manager_url == "http://127.0.0.1:9999"
    assert client.token == "tok"
    assert client.send_heartbeat() is True
    assert calls[-1][0].startswith("http://127.0.0.1:9999/api/heartbeat")

    old_stderr = sys.stderr
    buf = io.StringIO()
    sys.stderr = buf
    try:
        client.redirect_stderr(tee=True)
        print("ERROR something failed", file=sys.stderr)
        sys.stderr.flush()
        client.stop(restore_stderr=True)
        assert sys.stderr is buf
    finally:
        sys.stderr = old_stderr
    assert "something failed" in buf.getvalue()
    log_calls = [c for c in calls if c[0].endswith("/logs")]
    assert log_calls and log_calls[-1][1]["level"] == "ERROR"
    assert "something failed" in log_calls[-1][1]["msg"]


def test_manager_client_skips_stderr_redirect_when_supervised(monkeypatch):
    original_stderr = sys.stderr
    client = ManagerClient("svc_sup", transport=lambda u, p, h: (True, "ok"))
    monkeypatch.setenv("MANAGER_CLIENT_STDIO_SUPERVISED", "1")
    try:
        client.redirect_stderr(tee=False)
        assert sys.stderr is original_stderr
    finally:
        client.stop(restore_stderr=True)


def test_manager_client_errors_only_sends_snapshot_context(monkeypatch):
    calls: list[tuple[str, dict, dict]] = []
    responses: list[tuple[bool, str]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        if responses:
            return responses.pop(0)
        return True, "ok"

    client = ManagerClient("svc_err", transport=transport)
    # INFO/WARNING → только в кольцевой буфер, без HTTP (порог ERROR)
    assert client.send_log("INFO", "startup ok", stream="stderr") is True
    assert client.send_log("WARNING", "slow query", stream="stderr") is True
    assert calls == []
    # ERROR → HTTP-запрос и запрос снимка в ответе
    responses.append((True, json.dumps({"ok": True, "diagnostics": {"id": "d1", "lines": 10}})))
    assert client.send_log("ERROR", "boom", stream="stderr") is True
    log_url, log_payload, _ = calls[0]
    assert log_url.endswith("/api/services/svc_err/logs")
    assert log_payload["level"] == "ERROR" and log_payload["msg"] == "boom"
    # клиент сразу отправил снимок последних логов (включая INFO/WARNING)
    diag_url, diag_payload, _ = calls[1]
    assert diag_url.endswith("/api/services/svc_err/diagnostics")
    assert diag_payload["request_id"] == "d1"
    msgs = [e["msg"] for e in diag_payload["logs"]]
    assert "startup ok" in msgs and "slow query" in msgs and "boom" in msgs


def test_manager_client_forwards_existing_logging_handlers():
    """StreamHandler, созданный до start(), тоже уходит в менеджер; INFO/WARNING фильтруются по умолчанию."""
    import logging

    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        return True, "ok"

    logger = logging.getLogger("manager_client_test_logger")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    handler = logging.StreamHandler()  # запоминает текущий sys.stderr
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    client = ManagerClient("svc_log", transport=transport)
    old_stderr = sys.stderr
    try:
        client.redirect_stderr(tee=False)
        logger.info("starting request")
        logger.warning("slow request")
        logger.error("database connection failed")
    finally:
        client.stop(restore_stderr=True)
        logger.removeHandler(handler)
        handler.close()
        sys.stderr = old_stderr
    log_calls = [c for c in calls if c[0].endswith("/logs")]
    assert len(log_calls) == 1
    assert log_calls[0][1]["level"] == "ERROR"
    assert "database connection failed" in log_calls[0][1]["msg"]

    # Явно пониженный порог (WARNING) пропускает WARNING+ERROR, но не INFO.
    calls2: list[tuple[str, dict, dict]] = []
    logger2 = logging.getLogger("manager_client_test_logger_warning")
    logger2.propagate = False
    logger2.setLevel(logging.DEBUG)
    handler2 = logging.StreamHandler()
    logger2.addHandler(handler2)
    client2 = ManagerClient(
        "svc_log_warn",
        transport=lambda url, payload, headers: (calls2.append((url, payload, headers)) or True, "ok"),
        min_log_level="WARNING",
    )
    old_stderr = sys.stderr
    try:
        client2.redirect_stderr(tee=False)
        logger2.info("ignored info")
        logger2.warning("slow request")
        logger2.error("database connection failed")
    finally:
        client2.stop(restore_stderr=True)
        logger2.removeHandler(handler2)
        handler2.close()
        sys.stderr = old_stderr
    log_calls2 = [c for c in calls2 if c[0].endswith("/logs")]
    assert [c[1]["level"] for c in log_calls2] == ["WARNING", "ERROR"]


def test_manager_client_min_log_level_default_and_env_filter():
    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        return True, "ok"

    client = ManagerClient("svc_levels", transport=transport)
    assert client.min_log_level == "ERROR"
    assert client.send_log("INFO", "i") is True
    assert client.send_log("WARNING", "w") is True
    assert calls == []
    assert client.send_log("ERROR", "e") is True
    assert calls[-1][1]["level"] == "ERROR"

    client_warn = ManagerClient("svc_levels2", transport=transport, min_log_level="WARNING")
    assert client_warn.send_log("DEBUG", "d") is True
    assert client_warn.send_log("INFO", "i") is True
    assert calls[-1][1]["msg"] == "e"
    assert client_warn.send_log("WARN", "w") is True
    assert calls[-1][1]["level"] == "WARNING" and calls[-1][1]["msg"] == "w"

    old_env = os.environ.get("MANAGER_LOG_LEVEL")
    os.environ["MANAGER_LOG_LEVEL"] = "INFO"
    try:
        env_client = ManagerClient.from_env("svc_env_level", transport=transport)
        assert env_client.min_log_level == "INFO"
    finally:
        if old_env is None:
            os.environ.pop("MANAGER_LOG_LEVEL", None)
        else:
            os.environ["MANAGER_LOG_LEVEL"] = old_env


def test_install_is_idempotent_and_auto_install_skips_tests(monkeypatch):
    from manager_client import auto_install, install

    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        return True, "ok"

    # В тестовом процессе (APP_ENV=test/PYTEST_CURRENT_TEST) auto_install — no-op
    assert auto_install("svc_auto", transport=transport) is None

    c1 = install(
        "svc_install",
        transport=transport,
        heartbeat_interval=60.0,
        forward_stderr=False,
    )
    c2 = install(
        "svc_install",
        transport=transport,
        heartbeat_interval=60.0,
        forward_stderr=False,
    )
    try:
        assert c1 is c2
        assert c1._thread is not None and c1._thread.is_alive()
    finally:
        c1.stop(restore_stderr=False)

    # Явное отключение через env
    monkeypatch.setenv("MANAGER_CLIENT_DISABLED", "1")
    assert auto_install("svc_auto", transport=transport) is None


def test_process_memory_and_cpu_helpers():
    from manager_client import (
        process_cpu_times,
        process_handle_count,
        process_memory_stats,
        process_uptime_seconds,
    )

    current, peak = process_memory_stats()
    assert current > 0 and peak >= current
    assert process_memory_mb() > 0
    assert process_cpu_times() >= 0.0
    assert process_uptime_seconds() >= 0.0
    handles = process_handle_count()
    assert handles is None or handles >= 0


def test_manager_client_extra_provider_metrics():
    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        return True, "ok"

    client = ManagerClient(
        "svc_extra",
        transport=transport,
        extra_provider=lambda: {"queue": 7, "rps": 42.5},
    )
    assert client.send_heartbeat() is True
    payload = calls[-1][1]
    assert payload["queue"] == 7 and payload["rps"] == 42.5
    # Явно переданный extra имеет приоритет над провайдером
    assert client.send_heartbeat({"queue": 9}) is True
    assert calls[-1][1]["queue"] == 9

    # Ошибка провайдера не должна ломать heartbeat
    def broken_provider():
        raise RuntimeError("metrics boom")

    client2 = ManagerClient(
        "svc_extra2", transport=transport, extra_provider=broken_provider
    )
    assert client2.send_heartbeat() is True
    assert calls[-1][1]["service_name"] == "svc_extra2"


def test_manager_client_backoff_on_failures():
    """При недоступном менеджере клиент не долбит его на каждый лог."""
    calls: list[tuple[str, dict, dict]] = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        return False, "URLError: down"

    client = ManagerClient("svc_down", transport=transport)
    assert client.send_heartbeat() is False
    assert client.send_log("ERROR", "first") is False
    assert client.send_log("ERROR", "second") is False
    assert len(calls) == 1  # остальные попытки пропущены на время backoff


def test_manager_client_logs_connection_transitions_and_throttles_retries(monkeypatch):
    """Пишем только переходы связи: первое подключение, напоминания и восстановление."""
    import manager_client as mc

    clock = {"now": 1000.0}
    monkeypatch.setattr(mc.time, "monotonic", lambda: clock["now"])
    state = {"ok": False}
    calls: list[str] = []

    def transport(url, payload, headers):
        calls.append(url)
        return state["ok"], "ok" if state["ok"] else "URLError: down"

    client = mc.ManagerClient(
        "svc_conn", "http://127.0.0.1:8000", transport=transport
    )
    old_stderr = sys.stderr
    buf = io.StringIO()
    sys.stderr = buf
    try:
        client.redirect_stderr(tee=False)
        # 3 неудачные попытки: первая логируется, следующие подавляются до 60 с
        assert client.send_heartbeat() is False
        clock["now"] += 20
        assert client.send_heartbeat() is False
        clock["now"] += 20
        assert client.send_heartbeat() is False
        assert len(calls) == 3
        # спустя 60 с — напоминание с номером попытки и счётчиком подавленных
        clock["now"] += 40
        assert client.send_heartbeat() is False
        # менеджер поднялся — одно сообщение о подключении, дальше без спама
        state["ok"] = True
        clock["now"] += 20
        assert client.send_heartbeat() is True
        clock["now"] += 15
        assert client.send_heartbeat() is True
        # снова упал и восстановился — сообщение о восстановлении
        state["ok"] = False
        client._backoff_until = 0.0
        assert client.send_heartbeat() is False
        state["ok"] = True
        client._backoff_until = 0.0
        clock["now"] += 5
        assert client.send_heartbeat() is True
    finally:
        client.stop(restore_stderr=True)
        sys.stderr = old_stderr
    out = buf.getvalue()
    assert out.count("подключён к http://127.0.0.1:8000") == 1
    # Первая ошибка + напоминание спустя 60 с, затем новая после восстановления
    assert out.count("/api/heartbeat: URLError: down") == 3
    assert "попытка" not in out
    assert "повторов" not in out
    assert "неудачных попыток" not in out
    assert out.count("подключение восстановлено") == 1
    assert "недоступен" not in out and "ошибок:" not in out

    # Логирование событий подключения можно отключить
    silent = mc.ManagerClient(
        "svc_silent",
        "http://127.0.0.1:8000",
        transport=lambda url, payload, headers: (True, "ok"),
        log_connection_events=False,
    )
    out2 = io.StringIO()
    silent._saved_stderr = out2
    assert silent.send_heartbeat() is True
    assert out2.getvalue() == ""


def test_manager_client_log_connect_env(monkeypatch):
    monkeypatch.setenv("MANAGER_LOG_CONNECT", "0")
    client = ManagerClient.from_env("svc_noconn", transport=lambda u, p, h: (True, "ok"))
    assert client.log_connection_events is False
    monkeypatch.setenv("MANAGER_LOG_CONNECT", "1")
    client2 = ManagerClient.from_env("svc_conn2", transport=lambda u, p, h: (True, "ok"))
    assert client2.log_connection_events is True


def test_manager_client_can_silence_and_throttle_connection_errors(monkeypatch):
    import manager_client as mc

    clock = {"now": 1000.0}
    monkeypatch.setattr(mc.time, "monotonic", lambda: clock["now"])
    calls = []

    def failing_transport(url, payload, headers):
        calls.append(url)
        return False, "URLError: down"

    # Ошибки связи можно полностью отключить (менеджер закрыт окном)
    silent = mc.ManagerClient(
        "svc_silent_errors",
        "http://127.0.0.1:8000",
        transport=failing_transport,
        log_connection_errors=False,
    )
    out = io.StringIO()
    silent._saved_stderr = out
    assert silent.send_heartbeat() is False
    assert out.getvalue() == ""
    assert calls  # попытка отправки при этом происходит

    # Интервал троттлинга и флаг читаются из окружения
    monkeypatch.setenv("MANAGER_LOG_CONNECT_ERRORS", "0")
    monkeypatch.setenv("MANAGER_LOG_ERROR_INTERVAL", "120")
    env_client = mc.ManagerClient.from_env(
        "svc_env_errors", transport=failing_transport
    )
    assert env_client.log_connection_errors is False
    assert env_client.error_log_interval == 120.0

    monkeypatch.setenv("MANAGER_LOG_CONNECT_ERRORS", "1")
    monkeypatch.setenv("MANAGER_LOG_ERROR_INTERVAL", "30")
    env_client2 = mc.ManagerClient.from_env(
        "svc_env_errors2", transport=failing_transport
    )
    assert env_client2.log_connection_errors is True
    assert env_client2.error_log_interval == 30.0
    out2 = io.StringIO()
    env_client2._saved_stderr = out2
    assert env_client2.send_heartbeat() is False
    first = out2.getvalue()
    assert "URLError: down" in first
    clock["now"] += 10
    assert env_client2.send_heartbeat() is False
    assert out2.getvalue() == first  # троттлинг 30 с
    clock["now"] += 25
    assert env_client2.send_heartbeat() is False
    assert out2.getvalue().count("URLError: down") == 2


def test_process_memory_mb():
    value = process_memory_mb()
    assert isinstance(value, float) and value >= 0.0


def test_relative_paths_and_rag_config_fallback(monkeypatch, tmp_path):
    assert resolve_app_path("knowledge") == APP_DIR / "knowledge"
    assert resolve_app_path(str(tmp_path / "abs")) == tmp_path / "abs"

    # Относительный путь из настроек разрешается от APP_DIR
    monkeypatch.setenv("RAG_KNOWLEDGE_DIR", "knowledge")
    from rag.config import RagConfig

    assert RagConfig().knowledge_dir == APP_DIR / "knowledge"


def test_deepseek_api_key_from_token_file(monkeypatch, tmp_path):
    import app_config

    token_file = tmp_path / ".deepseek-token"
    token_file.write_text("  sk-ds-file  \n", encoding="utf-8")
    monkeypatch.setenv("LLM_DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setattr(app_config, "DEEPSEEK_TOKEN_PATH", token_file)
    assert app_config.read_deepseek_api_key() == "sk-ds-file"

    monkeypatch.setenv("LLM_DEEPSEEK_API_KEY", "sk-env")
    assert app_config.read_deepseek_api_key() == "sk-env"
