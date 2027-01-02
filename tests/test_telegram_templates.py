"""Тесты настраиваемого оформления Telegram-уведомлений."""

from __future__ import annotations

import json
from pathlib import Path

from application.notifications import TelegramNotifier
from settings.store import SettingsStore


def _notifier(tmp_path: Path, env: dict[str, str], sent: list[tuple]):
    base = {
        "TELEGRAM_ENABLED": "1",
        "TELEGRAM_BOT_TOKEN": "123:abc",
        "TELEGRAM_CHAT_ID": "777",
    }
    base.update(env)

    def sender(token, chat_id, text):
        sent.append((token, chat_id, text))
        return True, "ok"

    store = SettingsStore(lambda: tmp_path / ".env", defaults={}, environ=base)
    return TelegramNotifier(store, sender=sender)


def test_telegram_custom_html_template_and_escaping(tmp_path):
    sent: list[tuple] = []
    notifier = _notifier(
        tmp_path,
        {
            "TELEGRAM_PARSE_MODE": "HTML",
            "TELEGRAM_TEMPLATE_INCIDENT_CREATED": (
                "<b>#{incident_id}</b> {service_name}\n{summary}"
            ),
        },
        sent,
    )
    assert notifier.parse_mode == "HTML"
    assert notifier.notify_incident_created(5, "sAuth", "a < b & c") is True
    assert sent[-1][2] == "<b>#5</b> sAuth\na &lt; b &amp; c"


def test_telegram_custom_markdownv2_template_and_status(tmp_path):
    sent: list[tuple] = []
    notifier = _notifier(
        tmp_path,
        {
            "TELEGRAM_PARSE_MODE": "MarkdownV2",
            "TELEGRAM_TEMPLATE_SERVICE_STATUS": (
                "*{service_name}*: {old_status} -> {new_status}"
            ),
        },
        sent,
    )
    assert notifier.parse_mode == "MarkdownV2"
    assert notifier.notify_service_status("svc_1", "online", "errored") is True
    assert sent[-1][2] == "*svc\\_1*: online -> errored"


def test_telegram_custom_finished_templates(tmp_path):
    sent: list[tuple] = []
    notifier = _notifier(
        tmp_path,
        {
            "TELEGRAM_TEMPLATE_INCIDENT_DONE": "DONE {incident_id} {service_name} {status}",
            "TELEGRAM_TEMPLATE_INCIDENT_FAILED": (
                "FAILED {incident_id} {service_name} {error}"
            ),
        },
        sent,
    )
    assert notifier.notify_incident_finished(9, "svc_a", True) is True
    assert sent[-1][2] == "DONE 9 svc_a done"
    assert notifier.notify_incident_finished(9, "svc_a", False, "boom") is True
    assert sent[-1][2] == "FAILED 9 svc_a boom"


def test_telegram_http_payload_includes_parse_mode(tmp_path, monkeypatch):
    captured: dict = {}

    class _Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"ok": True, "description": "ok"}).encode("utf-8")

    def fake_urlopen(request, timeout=None):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return _Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    notifier = TelegramNotifier(
        SettingsStore(
            lambda: tmp_path / ".env",
            defaults={},
            environ={
                "TELEGRAM_ENABLED": "1",
                "TELEGRAM_BOT_TOKEN": "123:abc",
                "TELEGRAM_CHAT_ID": "777",
                "TELEGRAM_PARSE_MODE": "HTML",
            },
        )
    )
    ok, detail = notifier._http_send("123:abc", "777", "<b>hi</b>")
    assert ok is True and detail == "ok"
    assert captured["body"]["parse_mode"] == "HTML"
    assert captured["body"]["text"] == "<b>hi</b>"
