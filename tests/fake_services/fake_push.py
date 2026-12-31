"""Фейковый push-сервис: шлёт heartbeat (потоки/память) и логи в менеджер.

Пример:
    python fake_push.py --url http://127.0.0.1:8000 --service fake_push --once
    python fake_push.py --url http://127.0.0.1:8000 --service fake_push --interval 5
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLIENT_DIR = ROOT / "client"
if str(CLIENT_DIR) not in sys.path:
    sys.path.insert(0, str(CLIENT_DIR))

from manager_client import ManagerClient, process_memory_mb  # noqa: E402


def _worker_loop(stop: threading.Event) -> None:
    """Фоновый поток, чтобы в статистике было видно >1 потока."""
    while not stop.is_set():
        stop.wait(0.5)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--service", default="fake_push")
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--token", default="")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    client = ManagerClient.from_env(
        args.service,
        manager_url=args.url,
        token=args.token,
        heartbeat_interval=args.interval,
    )
    extra = {"queue": 0, "note": "fake_push test service"}

    if args.once:
        payload = client.collect_stats(extra)
        ok = client.send_heartbeat(extra)
        ok_log = client.send_log(
            "ERROR", "ERROR fake_push simulated error log line", stream="stderr"
        )
        print(
            json.dumps(
                {
                    "heartbeat_ok": ok,
                    "log_ok": ok_log,
                    "threads": payload["threads"],
                    "memory_mb": payload["memory_mb"],
                },
                ensure_ascii=False,
            )
        )
        return 0 if (ok and ok_log) else 1

    stop = threading.Event()
    worker = threading.Thread(target=_worker_loop, args=(stop,), daemon=True)
    worker.start()
    client.start(forward_stderr=True, tee=True)
    print(
        f"INFO fake_push started: service={args.service} manager={args.url} "
        f"interval={args.interval}",
        flush=True,
    )
    try:
        n = 0
        while True:
            n += 1
            print(
                f"INFO fake_push tick {n}: threads={threading.active_count()} "
                f"memory_mb={process_memory_mb()}",
                flush=True,
            )
            time.sleep(max(1.0, args.interval))
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        client.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
