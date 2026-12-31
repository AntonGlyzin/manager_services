"""Уведомления в Telegram (токен/chat_id берутся из настроек при каждом вызове)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Callable, Optional, Tuple

from app_config import get_settings_store
from settings.store import SettingsStore

Sender = Callable[[str, str, str], Tuple[bool, str]]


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
    def enabled(self) -> bool:
        return (
            self.store.get_bool("TELEGRAM_ENABLED", False)
            and bool(self.token)
            and bool(self.chat_id)
        )

    def _http_send(self, token: str, chat_id: str, text: str) -> Tuple[bool, str]:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = json.dumps(
            {
                "chat_id": chat_id,
                "text": text,
                "disable_web_page_preview": True,
            },
            ensure_ascii=False,
        ).encode("utf-8")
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
        try:
            ok, detail = self._sender(
                token,
                chat_id,
                "manager_services: тестовое сообщение — Telegram настроен",
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
        return {"ok": bool(ok), "detail": detail}

    # --- готовые события ---
    def notify_incident_created(
        self, incident_id: int, service_name: str, summary: str
    ) -> bool:
        text = (
            f"🚨 Инцидент #{incident_id} создан\n"
            f"Сервис: {service_name}\n"
            f"Сводка: {summary[:500]}"
        )
        return self.send(text)

    def notify_incident_finished(
        self,
        incident_id: int,
        service_name: str,
        ok: bool,
        error: Optional[str] = None,
    ) -> bool:
        if ok:
            text = f"✅ Инцидент #{incident_id} разобран\nСервис: {service_name}"
        else:
            text = (
                f"⚠️ Инцидент #{incident_id} не разобран\n"
                f"Сервис: {service_name}\nОшибка: {(error or 'неизвестно')[:400]}"
            )
        return self.send(text)

    def notify_service_status(
        self, service_name: str, old_status: str, new_status: str
    ) -> bool:
        icon = "🔴" if new_status in ("errored", "offline") else "🟢"
        return self.send(
            f"{icon} Сервис {service_name}: {old_status} → {new_status}"
        )
