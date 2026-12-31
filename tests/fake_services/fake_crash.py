"""Фейковый падающий сервис (аналог ошибки в sAuth): ZeroDivisionError после старта."""

from __future__ import annotations

import argparse
import sys
import time


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--delay", type=float, default=0.3)
    args = parser.parse_args()
    print("INFO fake_crash starting", flush=True)
    time.sleep(max(0.0, args.delay))
    print("CRITICAL fake_crash main execution critical error", file=sys.stderr, flush=True)
    print("1/0", file=sys.stderr, flush=True)
    print(1 / 0)


if __name__ == "__main__":
    main()
