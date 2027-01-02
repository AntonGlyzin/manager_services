"""Уведомления в Telegram (токен/chat_id/шаблоны берутся из настроек при каждом вызове).

Пользователь может оформить сообщения под свой чат: задать ``parse_mode``
(plain/HTML/MarkdownV2) и шаблоны событий в ``/settings``. Подстановки
``{incident_id}``, ``{service_name}`` и т.п. экранируются для выбранного режима,
чтобы спецсимволы в именах/сводках не ломали разметку Telegram.
"""

from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.request
from typing import Callable, Mapping, Optional, Tuple

from app_config import get_settings_store
from settings.store import SettingsStore
from settings.telegram_defaults import (
    DEFAULT_TG_INCIDENT_CREATED,
    DEFAULT_TG_INCIDENT_DONE,
    DEFAULT_TG_INCIDENT_FAILED,
    DEFAULT_TG_SERVICE_STATUS,
)

Sender = Callable[[str, str, str], Tuple[bool, str]]

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_MD_V2_SPECIAL = re.compile(r"([_*\[\]()~`>#+\-=|{}.!\\])")


def _render_template(template: str, values: Mapping[str, object]) -> str:
    """Подставить ``{name}`` в шаблон; неизвестные плейсхолдеры оставить как есть."""
    def repl(match: re.Match) -> str:
        key = match.group(1)
        if key in values:
            return str(values[key])
        return match.group(0)

    return _PLACEHOLDER_RE.sub(repl, template)


class TelegramNotifier:
    """Односторонние уведомления через Telegram Bot API (stdlib urllib)."""

    def __init__(
        self,
        settings_store: Optional[SettingsStore] = None,
        *,
        timeout: float = 5.0,
        sender: Optional[Sender] = None,
    ) -> None:
        self.store = settings_store if settings_store is not None else get_settings_store()
        self.timeout = timeout
        self._sender = sender or self._http_send

    @property
    def token(self) -> str:
        return self.store.get("TELEGRAM_BOT_TOKEN", "").strip()

    @property
    def chat_id(self) -> str:
        return self.store.get("TELEGRAM_CHAT_ID", "").strip()

    @property
    def parse_mode(self) -> str:
        """Нормализованный parse_mode: ``plain``, ``HTML`` или ``MarkdownV2``."""
        raw = str(self.store.get("TELEGRAM_PARSE_MODE", "plain") or "plain").strip().lower()
        if raw == "html":
            return "HTML"
        if raw in ("markdownv2", "markdown_v2"):
            return "MarkdownV2"
        return "plain"

    @property
    def enabled(self) -> bool:
        return (
            self.store.get_bool("TELEGRAM_ENABLED", False)
            and bool(self.token)
            and bool(self.chat_id)
        )

    def _escape(self, value: object) -> str:
        """Экранировать динамическое значение под выбранный parse_mode."""
        text = "" if value is None else str(value)
        mode = self.parse_mode
        if mode == "HTML":
            return html.escape(text, quote=False)
        if mode == "MarkdownV2":
            return _MD_V2_SPECIAL.sub(r"\\\1", text)
        return text

    def _template(self, key: str, default: str) -> str:
        raw = self.store.get(key, default)
        return raw if raw and raw.strip() else default

    def _render_event(self, key: str, default: str, context: Mapping[str, object]) -> str:
        """Отрендерить шаблон события с экранированием значений контекста."""
        escaped = {name: self._escape(value) for name, value in context.items()}
        return _render_template(self._template(key, default), escaped)

    def _http_send(self, token: str, chat_id: str, text: str) -> Tuple[bool, str]:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload_dict = {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if self.parse_mode in ("HTML", "MarkdownV2"):
            payload_dict["parse_mode"] = self.parse_mode
        payload = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                try:
                    data = json.loads(raw or "{}")
                except json.JSONDecodeError:
                    data = {}
                ok = bool(data.get("ok", 200 <= getattr(response, "status", 500) < 300))
                detail = str(data.get("description") or raw[:300] or "ok")
                return ok, detail
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
            return False, f"HTTP {exc.code}: {body[:300]}"
        except Exception as exc:  # noqa: BLE001 — сеть недоступна, не роняем приложение
            return False, f"{type(exc).__name__}: {exc}"

    def send(self, text: str) -> bool:
        """Отправить сообщение, если уведомления включены и настроены."""
        if not self.enabled:
            return False
        try:
            ok, detail = self._sender(self.token, self.chat_id, text)
        except Exception as exc:  # noqa: BLE001
            print(f"[telegram] ошибка отправки: {exc}")
            return False
        if not ok:
            print(f"[telegram] не отправлено: {detail}")
        return bool(ok)

    def send_test(self) -> dict:
        """Проверить токен/chat_id (кнопка «Проверить» в настройках)."""
        token, chat_id = self.token, self.chat_id
        if not token or not chat_id:
            return {
                "ok": False,
                "detail": "не заданы TELEGRAM_BOT_TOKEN и/или TELEGRAM_CHAT_ID",
            }
        text = self._escape(
            "manager_services: тестовое сообщение — Telegram настроен"
        )
        try:
            ok, detail = self._sender(token, chat_id, text)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
        return {"ok": bool(ok), "detail": detail}

    # --- готовые события ---
    def notify_incident_created(
        self, incident_id: int, service_name: str, summary: str
    ) -> bool:
        text = self._render_event(
            "TELEGRAM_TEMPLATE_INCIDENT_CREATED",
            DEFAULT_TG_INCIDENT_CREATED,
            {
                "incident_id": incident_id,
                "service_name": service_name,
                "summary": str(summary)[:500],
            },
        )
        return self.send(text)

    def notify_incident_finished(
        self,
        incident_id: int,
        service_name: str,
        ok: bool,
        error: Optional[str] = None,
    ) -> bool:
        icon = "✅" if ok else "⚠️"
        key = (
            "TELEGRAM_TEMPLATE_INCIDENT_DONE"
            if ok
            else "TELEGRAM_TEMPLATE_INCIDENT_FAILED"
        )
        default = (
            DEFAULT_TG_INCIDENT_DONE if ok else DEFAULT_TG_INCIDENT_FAILED
        )
        text = self._render_event(
            key,
            default,
            {
                "incident_id": incident_id,
                "service_name": service_name,
                "error": str(error or "неизвестно")[:400],
                "icon": icon,
                "status": "done" if ok else "failed",
                "ok": "true" if ok else "false",
            },
        )
        return self.send(text)

    def notify_service_status(
        self, service_name: str, old_status: str, new_status: str
    ) -> bool:
        icon = "🔴" if new_status in ("errored", "offline") else "🟢"
        text = self._render_event(
            "TELEGRAM_TEMPLATE_SERVICE_STATUS",
            DEFAULT_TG_SERVICE_STATUS,
            {
                "service_name": service_name,
                "old_status": old_status,
                "new_status": new_status,
                "icon": icon,
            },
        )
        return self.send(text)
