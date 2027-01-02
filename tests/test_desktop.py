"""Тесты desktop-режима: состояние окна, сервер, single-instance, логика attach/own."""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from fastapi import FastAPI, Response

from desktop.app import DesktopApp
from desktop.instance import (
    ActivationServer,
    InstanceLock,
    activate_existing,
    read_instance_port,
    remove_instance_info,
    write_instance_info,
)
from desktop.server import (
    MANAGER_SERVICE_HEADER,
    MANAGER_SERVICE_NAME,
    ManagerServer,
    bind_socket,
    probe_manager,
)
from desktop.state import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    WindowStateStore,
    default_state,
    load_state,
    normalize_state,
    relative_path,
    save_state,
)


# --- состояние окна ---
def test_state_defaults_and_normalize():
    assert default_state() == {
        "width": DEFAULT_WIDTH,
        "height": DEFAULT_HEIGHT,
        "x": None,
        "y": None,
        "maximized": False,
        "last_path": "/",
    }
    state = normalize_state(
        {
            "width": 10,
            "height": 999999,
            "x": 120,
            "y": -30,
            "maximized": 1,
            "last_path": "/incidents/4?tab=logs#top",
        }
    )
    assert state["width"] >= 800
    assert state["height"] == 10000
    assert state["x"] == 120 and state["y"] == -30
    assert state["maximized"] is True
    assert state["last_path"] == "/incidents/4?tab=logs#top"

    # небезопасные/битые значения отбрасываются
    bad = normalize_state(
        {
            "width": "nope",
            "x": True,
            "y": 5,
            "last_path": "//evil.example/",
        }
    )
    assert bad["width"] == DEFAULT_WIDTH
    assert bad["x"] is None and bad["y"] is None
    assert bad["last_path"] == "/"
    assert normalize_state("not-a-dict")["last_path"] == "/"


def test_state_save_load_and_corrupt_file(tmp_path):
    path = tmp_path / "desktop.json"
    assert load_state(path) == default_state()
    store = WindowStateStore(path)
    state = {
        "width": 1440,
        "height": 900,
        "x": 10,
        "y": 20,
        "maximized": True,
        "last_path": "/settings",
    }
    assert store.save(state) is True
    assert store.load() == state
    assert json.loads(path.read_text(encoding="utf-8"))["width"] == 1440

    path.write_text("{broken", encoding="utf-8")
    assert load_state(path) == default_state()


def test_relative_path_only_same_origin():
    base = "http://127.0.0.1:8000"
    assert relative_path("http://127.0.0.1:8000/incidents/7?x=1#log", base) == (
        "/incidents/7?x=1#log"
    )
    assert relative_path("http://127.0.0.1:8000", base) == "/"
    assert relative_path("https://example.com/", base) is None
    assert relative_path("http://127.0.0.1:8001/", base) is None
    assert relative_path(None, base) is None
    assert relative_path("about:blank", base) is None


# --- сервер и probe ---
class _HealthHandler(BaseHTTPRequestHandler):
    status = 200
    header_value = MANAGER_SERVICE_NAME
    body = b'{"status": "ok"}'

    def do_GET(self):  # noqa: N802 — имя метода HTTP-обработчика
        self.send_response(self.status)
        if self.header_value:
            self.send_header(MANAGER_SERVICE_HEADER, self.header_value)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):  # noqa: D401 — тишина в тестах
        return


def _serve_once(handler_cls):
    server = HTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def test_probe_manager_distinguishes_app_and_foreign_service():
    server, base = _serve_once(_HealthHandler)
    try:
        assert probe_manager(base, timeout=1.0) is True
    finally:
        server.shutdown()
        server.server_close()

    class ForeignHeader(_HealthHandler):
        header_value = "other_app"

    server2, base2 = _serve_once(ForeignHeader)
    try:
        assert probe_manager(base2, timeout=1.0) is False
    finally:
        server2.shutdown()
        server2.server_close()

    class NotManager(_HealthHandler):
        header_value = ""
        body = b'{"status": "other"}'

    server3, base3 = _serve_once(NotManager)
    try:
        assert probe_manager(base3, timeout=1.0) is False
    finally:
        server3.shutdown()
        server3.server_close()

    assert probe_manager("http://127.0.0.1:9", timeout=0.2) is False


def test_bind_socket_takes_next_free_port():
    # Заранее занять порт через обычный bind
    busy = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    busy.bind(("127.0.0.1", 0))
    busy.listen(1)
    busy_port = busy.getsockname()[1]
    try:
        sock, actual = bind_socket("127.0.0.1", busy_port, attempts=10)
    finally:
        busy.close()
    try:
        assert actual != busy_port
        assert actual > busy_port
        # Сокет действительно привязан к этому порту
        assert sock.getsockname()[1] == actual
    finally:
        sock.close()


def test_manager_server_starts_serves_health_and_stops():
    app = FastAPI()

    @app.get("/health")
    async def health(response: Response):
        response.headers[MANAGER_SERVICE_HEADER] = MANAGER_SERVICE_NAME
        return {"status": "ok"}

    # Находим свободный порт для теста
    probe_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe_sock.bind(("127.0.0.1", 0))
    free_port = probe_sock.getsockname()[1]
    probe_sock.close()
    sock, port = bind_socket("127.0.0.1", free_port)
    server = ManagerServer("127.0.0.1", port, sock, log_level="warning", app=app)
    try:
        server.start()
        assert server.wait_ready(timeout=15.0, interval=0.1)
        assert probe_manager(server.url, timeout=2.0) is True
        assert server.is_alive
    finally:
        server.stop(timeout=10.0)
    assert not server.is_alive


# --- single instance / IPC ---
def test_instance_lock_exclusive_and_reusable(tmp_path):
    path = tmp_path / "desktop.lock"
    first = InstanceLock(path)
    second = InstanceLock(path)
    assert first.acquire() is True
    assert second.acquire() is False
    first.release()
    assert second.acquire() is True
    second.release()


def test_activation_server_accepts_activate(tmp_path):
    activated = threading.Event()
    info = tmp_path / "desktop.instance.json"
    server = ActivationServer(activated.set)
    try:
        server.start()
        write_instance_info(info, server.port)
        assert read_instance_port(info) == server.port
        assert activate_existing(info, timeout=3.0) is True
        assert activated.wait(2.0)
    finally:
        server.stop()
        remove_instance_info(info, server.port)
    assert not info.exists()
    # Нет файла/сервера — активация быстро возвращает False
    assert activate_existing(info, timeout=0.2, interval=0.05) is False


# --- логика DesktopApp (attach vs own) без реального GUI ---
class _FakeEvent:
    def __init__(self) -> None:
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class _FakeEvents:
    def __init__(self) -> None:
        self.maximized = _FakeEvent()
        self.restored = _FakeEvent()
        self.minimized = _FakeEvent()
        self.closing = _FakeEvent()
        self.loaded = _FakeEvent()


class _FakeWindow:
    def __init__(self) -> None:
        self.events = _FakeEvents()
        self.loaded_urls = []
        self.loaded_html = []
        self.js = []
        self.current_url = None
        self.width = 1200
        self.height = 800
        self.x = 10
        self.y = 20
        self.shown = 0
        self.destroyed = False
        self.fullscreen = False

    def load_url(self, url):
        self.loaded_urls.append(url)
        self.current_url = url

    def load_html(self, html):
        self.loaded_html.append(html)
        self.current_url = None

    def get_current_url(self):
        return self.current_url

    def evaluate_js(self, script):
        self.js.append(script)

    def show(self):
        self.shown += 1

    def restore(self):
        self.shown += 1

    def destroy(self):
        self.destroyed = True

    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen


class _FakeServer:
    instances = []

    def __init__(self, host, port, sock, *, log_level="info", ready=True, error=None):
        self.host = host
        self.port = port
        self.sock = sock
        self.log_level = log_level
        self.ready = ready
        self.error = error
        self.started = False
        self.stopped = False
        _FakeServer.instances.append(self)

    @property
    def url(self):
        return f"http://{self.host}:{self.port}"

    def start(self):
        self.started = True

    def wait_ready(self, timeout=0, cancel=None):
        return self.ready

    def stop(self, timeout=30.0):
        self.stopped = True


def test_desktop_app_attaches_to_existing_manager_without_stopping_it(tmp_path):
    window = _FakeWindow()
    app = DesktopApp(
        "127.0.0.1",
        8000,
        state_path=tmp_path / "desktop.json",
        probe=lambda url, timeout=1.0: True,
    )
    app.state["last_path"] = "/settings"
    app.attach(window)
    app.bootstrap()
    assert app.owned is False
    assert app.server is None
    assert window.loaded_urls == ["http://127.0.0.1:8000/settings"]
    app.shutdown()
    assert app.owned is False


def test_desktop_app_starts_own_server_and_stops_on_shutdown(tmp_path):
    _FakeServer.instances.clear()
    window = _FakeWindow()
    app = DesktopApp(
        "127.0.0.1",
        8000,
        state_path=tmp_path / "desktop.json",
        probe=lambda url, timeout=1.0: False,
        port_binder=lambda host, port: (object(), 8001),
        server_factory=lambda host, port, sock, **kw: _FakeServer(host, port, sock, **kw),
    )
    app.attach(window)
    app.bootstrap()
    assert app.owned is True
    server = _FakeServer.instances[-1]
    assert server.started is True
    assert window.loaded_urls == ["http://127.0.0.1:8001/"]
    app.shutdown()
    assert app.owned is False
    assert server.stopped is True


def test_desktop_app_shows_error_page_when_server_fails(tmp_path):
    _FakeServer.instances.clear()
    window = _FakeWindow()
    app = DesktopApp(
        "127.0.0.1",
        8000,
        state_path=tmp_path / "desktop.json",
        probe=lambda url, timeout=1.0: False,
        port_binder=lambda host, port: (object(), 8002),
        server_factory=lambda host, port, sock, **kw: _FakeServer(
            host, port, sock, ready=False, error=RuntimeError("boom")
        ),
    )
    app.attach(window)
    app.bootstrap()
    assert window.loaded_html
    assert "boom" in window.loaded_html[-1]
    app.shutdown()


def test_run_py_hidden_python_script_mode(tmp_path):
    """Скрытый режим frozen-exe: запуск произвольного Python-скрипта."""
    import subprocess
    import sys

    script = tmp_path / "echo_args.py"
    script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "Path(sys.argv[1]).write_text('|'.join(sys.argv[2:]), encoding='utf-8')\n",
        encoding="utf-8",
    )
    out = tmp_path / "out.txt"
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, str(root / "run.py"), "--python-script", str(script), str(out), "a", "b"],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert out.read_text(encoding="utf-8") == "a|b"


def test_desktop_app_persists_state_and_injects_bridge(tmp_path):
    state_path = tmp_path / "desktop.json"
    window = _FakeWindow()
    window.current_url = "http://127.0.0.1:8000/reports?x=1"
    window.width = 1300
    window.height = 850
    window.x = 40
    window.y = 50
    app = DesktopApp(
        "127.0.0.1",
        8000,
        state_path=state_path,
        probe=lambda url, timeout=1.0: True,
    )
    app.attach(window)
    app.bootstrap()
    # Пользователь перешёл на другую страницу приложения
    window.current_url = "http://127.0.0.1:8000/reports?x=1"
    # on_loaded внедряет мост и обработчики только для origin приложения
    app.on_loaded()
    assert window.js and "__msDesktopBridge" in window.js[-1]
    assert "http://127.0.0.1:8000" in window.js[-1]
    app.persist_state()
    saved = load_state(state_path)
    assert saved["last_path"] == "/reports?x=1"
    assert saved["width"] == 1300
    assert saved["x"] == 40
    app.shutdown()
