"""Оконный режим manager_services: pywebview + встроенный веб-сервер.

Сценарий запуска:
1. если на целевом адресе уже работает менеджер (служба ОС / отдельный
   процесс), окно подключается к нему и НЕ останавливает его при закрытии;
2. иначе поднимается собственный uvicorn в фоновом потоке; при закрытии окна
   он штатно останавливается (push-сервисы и внешние службы не трогаются);
3. повторный запуск desktop-режима активирует уже открытое окно (single
   instance через файловую блокировку + локальный IPC).
"""

from __future__ import annotations

import html
import json
import logging
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from app_paths import DATA_DIR, RESOURCE_DIR
from desktop.instance import (
    ActivationServer,
    InstanceLock,
    activate_existing,
    remove_instance_info,
    write_instance_info,
)
from desktop.server import (
    DEFAULT_START_TIMEOUT,
    ManagerServer,
    base_url_for,
    bind_socket,
    probe_manager,
)
from desktop.state import WindowStateStore, relative_path

logger = logging.getLogger("desktop.app")

WINDOW_TITLE = "Менеджер сервисов — iMS"
MIN_WINDOW_SIZE = (800, 560)
BACKGROUND_COLOR = "#0f172a"

DESKTOP_LOCK_PATH = DATA_DIR / "desktop.lock"
DESKTOP_INFO_PATH = DATA_DIR / "desktop.instance.json"
DESKTOP_STATE_PATH = DATA_DIR / "desktop.json"
WEBVIEW_STORAGE_DIR = DATA_DIR / "webview"

_SPLASH_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>Менеджер сервисов</title>
<style>
  html,body{height:100%;margin:0;background:#0f172a;color:#e2e8f0;
    font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
  .wrap{height:100%;display:flex;align-items:center;justify-content:center;flex-direction:column;gap:18px}
  .logo{font-size:30px;font-weight:700;color:#38bdf8;letter-spacing:.04em}
  .spinner{width:34px;height:34px;border:3px solid #334155;border-top-color:#38bdf8;border-radius:50%;
    animation:spin 0.9s linear infinite}
  .hint{color:#94a3b8;font-size:14px}
  @keyframes spin{to{transform:rotate(360deg)}}
</style></head><body>
<div class="wrap">
  <div class="logo">iMS</div>
  <div class="spinner"></div>
  <div class="hint">Запуск менеджера сервисов…</div>
</div>
</body></html>
"""

_ERROR_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>Ошибка запуска</title>
<style>
  html,body{height:100%;margin:0;background:#0f172a;color:#e2e8f0;
    font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
  .wrap{max-width:760px;margin:0 auto;padding:48px 24px}
  h1{font-size:22px;color:#f87171;margin:0 0 14px}
  .detail{white-space:pre-wrap;background:#1e293b;border:1px solid #334155;border-radius:10px;
    padding:14px;font-size:13.5px;line-height:1.5}
  .muted{color:#94a3b8;font-size:13px;margin-top:14px;line-height:1.5}
  button{margin-top:18px;background:#0ea5e9;border:none;border-radius:8px;padding:9px 16px;
    color:#001;font-weight:600;font-size:14px;cursor:pointer}
  button:disabled{opacity:.5;cursor:not-allowed}
</style></head><body>
<div class="wrap">
  <h1>Не удалось открыть менеджер сервисов</h1>
  <div class="detail">__DETAIL__</div>
  <div class="muted">Лог менеджера: __LOG_PATH__<br>
  Если менеджер уже установлен службой ОС на другом порту, укажите его:
  <code>--desktop --port &lt;порт&gt;</code>.</div>
  <button id="retry" disabled>Повторить</button>
</div>
<script>
  window.addEventListener('pywebviewready', function () {
    var b = document.getElementById('retry');
    if (b) b.disabled = false;
  });
  document.getElementById('retry').addEventListener('click', function () {
    var b = document.getElementById('retry');
    if (b) b.disabled = true;
    if (window.pywebview && window.pywebview.api && window.pywebview.api.retry) {
      window.pywebview.api.retry();
    }
  });
</script>
</body></html>
"""

_DESKTOP_JS = r"""
(function () {
  var origin = __BASE_ORIGIN__;
  if (window.__msDesktopBridge) { window.__msDesktopOrigin = origin; return; }
  window.__msDesktopBridge = true;
  window.__msDesktopOrigin = origin;

  function api() { return (window.pywebview && window.pywebview.api) || null; }
  function openExternal(href) {
    var a = api();
    if (a && a.open_external) { a.open_external(href); return true; }
    return false;
  }
  function parseUrl(href) {
    try { return new URL(href, window.location.href); } catch (e) { return null; }
  }

  document.addEventListener('click', function (ev) {
    if (ev.defaultPrevented || ev.button !== 0) return;
    var target = ev.target;
    var link = target && target.closest ? target.closest('a[href]') : null;
    if (!link) return;
    if (link.hasAttribute('download')) return;
    var href = link.getAttribute('href') || '';
    if (!href || href.charAt(0) === '#' || href.toLowerCase().indexOf('javascript:') === 0) return;
    var url = parseUrl(link.href || href);
    if (!url) return;
    var isHttp = url.protocol === 'http:' || url.protocol === 'https:';
    if (isHttp && url.origin !== origin) {
      ev.preventDefault();
      ev.stopPropagation();
      if (!openExternal(url.href)) window.location.href = url.href;
      return;
    }
    if (link.target === '_blank' && isHttp) {
      ev.preventDefault();
      ev.stopPropagation();
      window.location.href = url.href;
    }
  }, true);

  var originalOpen = window.open;
  window.open = function (url, target, features) {
    if (!url) return null;
    var u = parseUrl(url);
    if (!u) return null;
    if (u.protocol === 'http:' || u.protocol === 'https:') {
      if (u.origin === origin) { window.location.href = u.href; return null; }
      if (openExternal(u.href)) return null;
      window.location.href = u.href;
      return null;
    }
    return originalOpen ? originalOpen.call(window, url, target, features) : null;
  };

  document.addEventListener('keydown', function (ev) {
    var a = api();
    var key = ev.key || '';
    var lower = key.toLowerCase();
    if (key === 'F5' || ((ev.ctrlKey || ev.metaKey) && lower === 'r')) {
      ev.preventDefault();
      if (a && a.reload) a.reload(); else window.location.reload();
      return;
    }
    if (ev.altKey && key === 'ArrowLeft') {
      ev.preventDefault();
      if (a && a.back) a.back(); else history.back();
      return;
    }
    if (ev.altKey && key === 'ArrowRight') {
      ev.preventDefault();
      if (a && a.forward) a.forward(); else history.forward();
      return;
    }
    if (key === 'F11') {
      ev.preventDefault();
      if (a && a.toggle_fullscreen) a.toggle_fullscreen();
      return;
    }
    if ((ev.ctrlKey || ev.metaKey) && ev.shiftKey && lower === 'o') {
      ev.preventDefault();
      if (a && a.open_in_browser) a.open_in_browser();
      return;
    }
    if (ev.altKey && key === 'Home') {
      ev.preventDefault();
      if (a && a.home) a.home();
      return;
    }
  }, true);
})();
"""


def ensure_std_streams() -> None:
    """Подставить devnull вместо отсутствующих stdout/stderr (pythonw/GUI)."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            try:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            except OSError:
                pass


def _error_html(detail: str) -> str:
    try:
        from app_logging import get_manager_log_path

        log_path = str(get_manager_log_path())
    except Exception:  # noqa: BLE001
        log_path = str(DATA_DIR.parent / "logs" / "manager.log")
    return (
        _ERROR_HTML.replace("__DETAIL__", html.escape(str(detail)))
        .replace("__LOG_PATH__", html.escape(log_path))
    )


def close_boot_splash(*_args) -> None:
    """Закрыть заставку bootloader-а PyInstaller (после появления окна)."""
    try:
        import pyi_splash  # type: ignore

        pyi_splash.close()
    except Exception:  # noqa: BLE001 — модуль есть только в собранном exe
        pass


def _fatal_error(message: str) -> None:
    """Сообщить о фатальной ошибке окна (в лог, stderr и MessageBox на Windows)."""
    logger.error("%s", message)
    try:
        print(message, file=sys.stderr)
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, str(message), WINDOW_TITLE, 0x10)
        except Exception:  # noqa: BLE001
            pass


def _default_icon_path() -> Optional[Path]:
    # WinForms принимает только .ico, GTK/Qt — .png.
    name = "icon.ico" if sys.platform == "win32" else "icon.png"
    for base in (RESOURCE_DIR, DATA_DIR.parent):
        path = Path(base) / "assets" / name
        if path.is_file():
            return path
    return None


class DesktopApi:
    """Мост JS ↔ Python (window.pywebview.api) для окна и in-page скриптов."""

    def __init__(self, app: "DesktopApp") -> None:
        self._app = app

    def open_external(self, url: str) -> bool:
        return self._app.open_external(url)

    def open_in_browser(self) -> bool:
        return self._app.open_in_browser()

    def back(self) -> None:
        self._app.go_back()

    def forward(self) -> None:
        self._app.go_forward()

    def home(self) -> None:
        self._app.go_home()

    def reload(self) -> None:
        self._app.reload()

    def toggle_fullscreen(self) -> None:
        self._app.toggle_fullscreen()

    def retry(self) -> None:
        self._app.retry()

    def close(self) -> None:
        self._app.close_window()


class DesktopApp:
    """Логика desktop-окна: выбор backend (attach/own), меню, состояние."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8000,
        *,
        log_level: str = "info",
        debug: bool = False,
        state_path: Optional[Path] = None,
        server_factory=ManagerServer,
        probe=probe_manager,
        port_binder=bind_socket,
        startup_timeout: float = DEFAULT_START_TIMEOUT,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.log_level = log_level
        self.debug = debug
        self._store = WindowStateStore(Path(state_path or DESKTOP_STATE_PATH))
        self.state: Dict[str, Any] = self._store.load()
        self.window: Any = None
        self.base_url: Optional[str] = None
        self.origin: Optional[str] = None
        self.owned = False
        self.server: Optional[ManagerServer] = None
        self.api = DesktopApi(self)
        self._server_factory = server_factory
        self._probe = probe
        self._port_binder = port_binder
        self._startup_timeout = float(startup_timeout)
        self._backend_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._retry_running = False
        self._maximized = bool(self.state.get("maximized", False))
        self._minimized = False
        self._closed = False
        self._last_error: Optional[str] = None

    # --- привязка окна и события ---
    def attach(self, window: Any) -> None:
        """Запомнить окно pywebview и подписать его события."""
        self.window = window
        window.events.maximized += self.on_maximized
        window.events.restored += self.on_restored
        window.events.minimized += self.on_minimized
        window.events.closing += self.on_closing
        window.events.loaded += self.on_loaded

    def on_maximized(self, *_args) -> None:
        self._maximized = True

    def on_minimized(self, *_args) -> None:
        self._minimized = True

    def on_restored(self, *_args) -> None:
        self._minimized = False
        self._maximized = False

    def on_closing(self, *_args) -> None:
        self.persist_state()
        self._closed = True

    def on_loaded(self, *_args) -> None:
        """После каждой загрузки страницы приложения внедрить desktop-мост."""
        if self.window is None or not self.base_url or not self.origin:
            return
        try:
            current = self.window.get_current_url()
        except Exception:  # noqa: BLE001
            return
        if relative_path(current, self.base_url) is None:
            return
        script = _DESKTOP_JS.replace(
            "__BASE_ORIGIN__", json.dumps(self.origin)
        )
        try:
            self.window.evaluate_js(script)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Не удалось внедрить desktop-скрипт: %s", exc)

    # --- запуск backend ---
    def bootstrap(self, *_args) -> None:
        """Вызывается pywebview в фоновом потоке после старта GUI."""
        with self._backend_lock:
            if self._stop_event.is_set():
                return
            try:
                self._start_backend_locked()
            except Exception as exc:  # noqa: BLE001 — покажем ошибку в окне
                logger.exception("Ошибка запуска backend desktop-режима")
                self._last_error = f"{type(exc).__name__}: {exc}"
                self._load_error(self._last_error)

    def _start_backend_locked(self) -> None:
        window = self.window
        preferred_url = base_url_for(self.host, self.port)
        logger.info("Проверяю запущенный менеджер: %s", preferred_url)
        if self._probe(preferred_url, 1.0):
            # Уже запущенный менеджер (например, служба ОС): подключаемся,
            # при закрытии окна НЕ останавливаем его.
            logger.info("Подключаюсь к уже запущенному менеджеру: %s", preferred_url)
            self.base_url = preferred_url
            self.owned = False
            self._load_app_locked(preferred_url)
            return
        if self._stop_event.is_set():
            return
        sock, actual_port = self._port_binder(self.host, self.port)
        self.base_url = base_url_for(self.host, actual_port)
        server = self._server_factory(
            self.host,
            actual_port,
            sock,
            log_level=self.log_level,
        )
        self.server = server
        self.owned = True
        logger.info("Запускаю собственный веб-сервер: %s", self.base_url)
        server.start()
        ready = server.wait_ready(
            timeout=self._startup_timeout,
            cancel=self._stop_event.is_set,
        )
        if self._stop_event.is_set():
            self._stop_server_locked()
            return
        if not ready:
            detail = server.error or (
                f"сервер не ответил на /health за {self._startup_timeout:.0f} с"
            )
            self._last_error = str(detail)
            logger.error("Веб-сервер не запустился: %s", detail)
            self._stop_server_locked()
            self._load_error(self._last_error)
            return
        self._load_app_locked(self.base_url)

    def _load_app_locked(self, base_url: str) -> None:
        self._last_error = None
        self.origin = _origin_of(base_url)
        path = str(self.state.get("last_path") or "/")
        url = base_url.rstrip("/") + path
        logger.info("Открываю в окне: %s", url)
        try:
            self.window.load_url(url)
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось загрузить URL в окно")

    def _load_error(self, detail: str) -> None:
        if self.window is None:
            return
        try:
            self.window.load_html(_error_html(detail))
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось показать страницу ошибки")

    def retry(self) -> None:
        """Повторить запуск backend со страницы ошибки."""
        if self._stop_event.is_set() or self._closed:
            return
        if self._retry_running:
            return
        self._retry_running = True

        def _run() -> None:
            try:
                with self._backend_lock:
                    if self._stop_event.is_set():
                        return
                    self._stop_server_locked()
                    self.base_url = None
                    self.origin = None
                    self._last_error = None
                    if self.window is not None:
                        try:
                            self.window.load_html(_SPLASH_HTML)
                        except Exception:  # noqa: BLE001
                            pass
                    self._start_backend_locked()
            except Exception as exc:  # noqa: BLE001
                logger.exception("Повторный запуск backend не удался")
                self._last_error = f"{type(exc).__name__}: {exc}"
                self._load_error(self._last_error)
            finally:
                self._retry_running = False

        threading.Thread(target=_run, name="desktop-retry", daemon=True).start()

    def _stop_server_locked(self) -> None:
        server = self.server
        self.server = None
        self.owned = False
        if server is not None:
            server.stop()
            if server.error is not None and self._last_error is None:
                self._last_error = str(server.error)

    def shutdown(self) -> None:
        """Остановить только собственный сервер; чужой (службу) не трогаем."""
        self._stop_event.set()
        with self._backend_lock:
            self._stop_server_locked()

    def activate(self) -> None:
        """Показать/восстановить окно при повторном запуске desktop-режима."""
        window = self.window
        if window is None:
            return
        try:
            if self._minimized:
                window.restore()
                self._minimized = False
            window.show()
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось активировать окно")

    # --- состояние окна ---
    def persist_state(self, *_args) -> None:
        window = self.window
        if window is None:
            return
        state = dict(self.state)
        state["maximized"] = bool(self._maximized)
        try:
            if not self._minimized and not self._maximized:
                width = int(window.width)
                height = int(window.height)
                x = int(window.x)
                y = int(window.y)
                if width >= 200 and height >= 100:
                    state.update(width=width, height=height, x=x, y=y)
            if self.base_url:
                path = relative_path(window.get_current_url(), self.base_url)
                if path:
                    state["last_path"] = path
        except Exception as exc:  # noqa: BLE001 — окно могло уже закрыться
            logger.debug("Не удалось прочитать геометрию окна: %s", exc)
        self.state = state
        self._store.save(state)

    # --- действия меню/JS ---
    def current_url(self) -> str:
        window = self.window
        if window is not None:
            try:
                url = window.get_current_url()
                if url and str(url).startswith(("http://", "https://")):
                    return str(url)
            except Exception:  # noqa: BLE001
                pass
        return self.base_url or ""

    def open_external(self, url: str) -> bool:
        try:
            scheme = urlsplit(str(url)).scheme.lower()
        except ValueError:
            return False
        if scheme not in ("http", "https", "mailto"):
            return False
        try:
            webbrowser.open(str(url))
            return True
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось открыть URL в браузере: %s", url)
            return False

    def open_in_browser(self) -> bool:
        url = self.current_url()
        if not url:
            return False
        return self.open_external(url)

    def _run_js(self, script: str) -> None:
        if self.window is None:
            return
        try:
            self.window.evaluate_js(script)
        except Exception:  # noqa: BLE001
            logger.debug("Не удалось выполнить JS: %s", script, exc_info=True)

    def go_back(self) -> None:
        self._run_js("window.history.back()")

    def go_forward(self) -> None:
        self._run_js("window.history.forward()")

    def go_home(self) -> None:
        if self.base_url:
            try:
                self.window.load_url(self.base_url.rstrip("/") + "/")
                return
            except Exception:  # noqa: BLE001
                pass
        self._run_js("window.location.href = '/'")

    def reload(self) -> None:
        if self._last_error is not None:
            self.retry()
            return
        self._run_js("window.location.reload()")

    def toggle_fullscreen(self) -> None:
        if self.window is not None:
            try:
                self.window.toggle_fullscreen()
            except Exception:  # noqa: BLE001
                logger.debug("Не удалось переключить полноэкранный режим", exc_info=True)

    def close_window(self) -> None:
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:  # noqa: BLE001
                logger.debug("Не удалось закрыть окно", exc_info=True)

    def build_menu(self, webview_module: Any) -> List[Any]:
        """Собрать нативное меню окна (поддерживается Windows/macOS/Qt/GTK)."""
        try:
            from webview.menu import Menu, MenuAction, MenuSeparator
        except Exception:  # noqa: BLE001
            return []
        return [
            Menu(
                "Файл",
                [
                    MenuAction("Открыть в браузере (Ctrl+Shift+O)", self.open_in_browser),
                    MenuSeparator(),
                    MenuAction("Выход", self.close_window),
                ],
            ),
            Menu(
                "Переход",
                [
                    MenuAction("Назад (Alt+←)", self.go_back),
                    MenuAction("Вперёд (Alt+→)", self.go_forward),
                    MenuAction("На главную (Alt+Home)", self.go_home),
                    MenuSeparator(),
                    MenuAction("Обновить (F5)", self.reload),
                ],
            ),
            Menu(
                "Вид",
                [
                    MenuAction("Во весь экран (F11)", self.toggle_fullscreen),
                ],
            ),
        ]


def _origin_of(base_url: str) -> str:
    parts = urlsplit(base_url)
    return f"{parts.scheme}://{parts.netloc}"


def _webview_kwargs(app: DesktopApp) -> Dict[str, Any]:
    state = app.state
    x = state.get("x")
    y = state.get("y")
    if x is None or y is None:
        x = None
        y = None
    return {
        "width": int(state.get("width") or 1280),
        "height": int(state.get("height") or 840),
        "x": x,
        "y": y,
        "maximized": bool(state.get("maximized", False)),
    }


def run_desktop(
    host: str = "127.0.0.1",
    port: int = 8000,
    *,
    log_level: str = "info",
    color: bool = False,
    debug: bool = False,
    state_path: Optional[Path] = None,
    lock_path: Optional[Path] = None,
    info_path: Optional[Path] = None,
) -> int:
    """Запустить веб-консоль в нативном окне. Возвращает код выхода."""
    ensure_std_streams()
    try:
        import webview
    except Exception as exc:  # noqa: BLE001
        _fatal_error(
            "Не установлен pywebview — оконный режим недоступен.\n"
            f"Установите: pip install pywebview (ошибка: {exc})"
        )
        return 1

    lock_file = Path(lock_path or DESKTOP_LOCK_PATH)
    info_file = Path(info_path or DESKTOP_INFO_PATH)
    lock = InstanceLock(lock_file)
    if not lock.acquire():
        logger.info("Desktop-окно уже запущено — активирую существующее")
        if activate_existing(info_file, timeout=8.0):
            return 0
        _fatal_error(
            "Другой экземпляр менеджера уже запущен, но не отвечает на запрос "
            "активации окна. Закройте его или повторите попытку позже."
        )
        return 1

    app = DesktopApp(
        host,
        port,
        log_level=log_level,
        debug=debug,
        state_path=state_path,
    )
    activation = ActivationServer(app.activate)
    try:
        kwargs = _webview_kwargs(app)
        window = webview.create_window(
            WINDOW_TITLE,
            html=_SPLASH_HTML,
            js_api=app.api,
            width=kwargs["width"],
            height=kwargs["height"],
            x=kwargs["x"],
            y=kwargs["y"],
            min_size=MIN_WINDOW_SIZE,
            resizable=True,
            maximized=kwargs["maximized"],
            background_color=BACKGROUND_COLOR,
            text_select=True,
            zoomable=True,
        )
        if window is None:
            _fatal_error("Не удалось создать окно (webview вернул None).")
            return 1
        app.attach(window)
        # Как только нативное окно показалось (с splash-HTML внутри), убираем
        # заставку bootloader-а — переход без «чёрного экрана».
        window.events.shown += close_boot_splash
        activation.start()
        write_instance_info(info_file, activation.port)
        menu = app.build_menu(webview)
        storage = WEBVIEW_STORAGE_DIR
        try:
            storage.mkdir(parents=True, exist_ok=True)
        except OSError:
            storage = DATA_DIR
            try:
                storage.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
        icon = _default_icon_path()
        webview.start(
            func=app.bootstrap,
            args=(window,),
            debug=debug,
            private_mode=False,
            storage_path=str(storage),
            menu=menu,
            icon=str(icon) if icon is not None else None,
        )
        return 0
    except Exception as exc:  # noqa: BLE001 — включая WebViewException
        logger.exception("Не удалось запустить desktop-режим")
        _fatal_error(f"Не удалось запустить окно менеджера сервисов:\n{exc}")
        return 1
    finally:
        close_boot_splash()
        try:
            activation.stop()
        except Exception:  # noqa: BLE001
            pass
        remove_instance_info(info_file, activation.port)
        try:
            app.shutdown()
        except Exception:  # noqa: BLE001
            logger.exception("Ошибка остановки desktop-сервера")
        lock.release()


__all__ = [
    "DesktopApi",
    "DesktopApp",
    "WINDOW_TITLE",
    "ensure_std_streams",
    "run_desktop",
]
