"""Фейковый здоровый сервис: HTTP /health + периодические INFO-логи.

Запуск: python fake_healthy.py [--port 8101] [--interval 1.0]
"""

from __future__ import annotations

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path in ("/health", "/api/health"):
            body = json.dumps({"status": "ok", "service": "fake_healthy"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):  # noqa: A003
        print("INFO access " + (fmt % args), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8101)
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.timeout = 0.5
    print(f"INFO fake_healthy started on 127.0.0.1:{args.port}", flush=True)
    last_log = 0.0
    try:
        while True:
            server.handle_request()
            now = time.time()
            if now - last_log >= max(0.1, args.interval):
                print("INFO fake_healthy heartbeat ok", flush=True)
                last_log = now
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
