"""Проверка интеграции Sentry без внешнего сервиса.

Поднимаем локальный HTTP-приёмник, эмулирующий ingest-эндпоинт Sentry,
инициализируем sentry_sdk с DSN на него, отправляем тестовое исключение и
проверяем, что событие реально дошло (эндпоинт, release, environment, тег service).
"""

from __future__ import annotations

import gzip
import os
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

received: list[dict] = []


class _Sink(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        enc = (self.headers.get("Content-Encoding") or "").lower()
        try:
            if enc == "gzip":
                raw = gzip.decompress(raw)
            elif enc == "deflate":
                raw = zlib.decompress(raw)
        except Exception:
            pass
        body = raw.decode("utf-8", errors="replace")
        received.append({"path": self.path, "body": body})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"id":"check"}')

    def log_message(self, *args):  # тишина в консоли
        pass


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Sink)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    os.environ["SENTRY_DSN"] = f"http://publickey@127.0.0.1:{port}/1"
    os.environ["SENTRY_ENVIRONMENT"] = "local"
    os.environ["SENTRY_RELEASE"] = "manager_services@0.4.0-check"

    from observability import init_sentry

    if not init_sentry("web"):
        print("ПРОВАЛ: init_sentry вернул False (SENTRY_DSN не задан?)")
        return 1

    import sentry_sdk

    try:
        raise RuntimeError("sentry integration check")
    except RuntimeError as exc:
        sentry_sdk.capture_exception(exc)
    sentry_sdk.flush(timeout=10)
    server.shutdown()

    print(f"приёмник получил запросов: {len(received)}")
    if not received:
        print("ПРОВАЛ: Sentry ничего не отправил")
        return 1
    body = received[0]["body"]
    checks = {
        "endpoint /api/1/envelope": received[0]["path"].startswith("/api/1/envelope"),
        "release": "manager_services@0.4.0-check" in body,
        "environment": '"environment":"local"' in body or '"environment": "local"' in body,
        "service tag": '"service":"web"' in body or '"service": "web"' in body,
        "exception": "sentry integration check" in body,
    }
    for name, ok in checks.items():
        print(f"  {name}: {'OK' if ok else 'НЕТ'}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
