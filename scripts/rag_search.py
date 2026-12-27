"""CLI: поиск по собранному RAG-индексу.

Запуск:  python scripts/rag_search.py "payment gateway timeout" [--no-rerank] [-k 5]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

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
    ap = argparse.ArgumentParser(description="Поиск по RAG-индексу")
    ap.add_argument("query", help="поисковый запрос")
    ap.add_argument(
        "--no-rerank", action="store_true", help="без реранкинга (только гибрид)"
    )
    ap.add_argument("-k", "--top-k", type=int, default=None, help="сколько результатов")
    args = ap.parse_args()

    pipeline = RagPipeline(RagConfig())
    pipeline.load()
    results = pipeline.search(
        args.query, rerank=not args.no_rerank, top_k=args.top_k
    )

    print(f"Запрос: {args.query!r}  (реранкинг: {not args.no_rerank})")
    for rank, res in enumerate(results, 1):
        preview = res.chunk.text.replace("\n", " ")[:120]
        print(f"  {rank}. [{res.score:+.3f}] ({res.stage}) {res.chunk.id}")
        print(f"       {preview}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
