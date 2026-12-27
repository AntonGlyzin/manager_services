"""CLI: построить (или пересобрать) индекс RAG из каталога knowledge/.

Запуск:  python scripts/rag_index.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# делаем пакет rag импортируемым при запуске скрипта из корня проекта
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# на Windows консоль по умолчанию не UTF-8 — иначе русский текст = кракозябры
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

from rag.config import RagConfig  # noqa: E402
from rag.pipeline import RagPipeline  # noqa: E402


def main() -> int:
    config = RagConfig()
    print(f"[rag] корпус:  {config.knowledge_dir}")
    print(f"[rag] индекс:  {config.index_dir}")
    print(f"[rag] embed:   {config.embed_model}")
    print("[rag] строю индекс (первый раз скачивает модель)...")

    pipeline = RagPipeline(config)
    n = pipeline.build()
    print(f"[rag] готово: проиндексировано чанков = {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
