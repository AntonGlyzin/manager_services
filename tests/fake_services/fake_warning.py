"""Фейковый сервис с WARNING в stderr: проверяет маршрутизацию логов.

INFO и WARNING должны попадать в out.log, ERROR/CRITICAL — в err.log.
"""

from __future__ import annotations

import argparse
import sys
import time


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="напечатать одну пачку и выйти")
    args = parser.parse_args()
    for i in range(1, 4):
        print(f"INFO fake_warning iteration {i}", flush=True)
        print(f"WARNING fake_warning slow response {i}", file=sys.stderr, flush=True)
        time.sleep(0.15)
    print("ERROR fake_warning simulated failure", file=sys.stderr, flush=True)
    print("CRITICAL fake_warning fatal", file=sys.stderr, flush=True)
    if not args.once:
        time.sleep(0.2)


if __name__ == "__main__":
    main()
