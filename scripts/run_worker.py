"""CLI-обёртка для запуска AI Worker (удобно для pm2).

Запуск:  python scripts/run_worker.py --once   # разобрать очередь и выйти
         python scripts/run_worker.py --loop   # демон (polling)
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ai.worker import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
