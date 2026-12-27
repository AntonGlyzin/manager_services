"""CLI: оценка на golden set — сравнение «гибрид» vs «гибрид + реранкинг».

Запуск:  python scripts/rag_eval.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# на Windows консоль по умолчанию не UTF-8 — иначе русский текст = кракозябры
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

from rag.config import RagConfig  # noqa: E402
from rag.evaluate import evaluate, load_golden_set  # noqa: E402
from rag.pipeline import RagPipeline  # noqa: E402


def _fmt(res: dict) -> str:
    h = res["hit@k"]
    return (
        f"hit@1={h[1]:.2f}  hit@3={h[3]:.2f}  hit@5={h[5]:.2f}  MRR={res['mrr']:.2f}"
    )


def main() -> int:
    config = RagConfig()
    golden_path = ROOT / "data" / "golden_set.json"
    golden = load_golden_set(golden_path)
    print(f"[eval] golden set: {golden_path.name} ({len(golden)} запросов)")

    pipeline = RagPipeline(config)
    pipeline.load()

    without = evaluate(pipeline, golden, rerank=False)
    with_rr = evaluate(pipeline, golden, rerank=True)

    print()
    print(f"  гибрид (без реранка):   {_fmt(without)}")
    print(f"  гибрид + реранкинг:     {_fmt(with_rr)}")
    print()
    if with_rr["misses"]:
        print("  промахи (с реранкингом):")
        for q in with_rr["misses"]:
            print(f"    - {q}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
