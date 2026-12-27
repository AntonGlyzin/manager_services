"""Диагностика: показать позицию правильного ответа по каждому вопросу golden set
до и после реранкинга. Временный скрипт для наглядности."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
for s in (sys.stdout, sys.stderr):
    try:
        s.reconfigure(encoding="utf-8")
    except Exception:
        pass

from rag.config import RagConfig
from rag.evaluate import _matches, load_golden_set
from rag.pipeline import RagPipeline

p = RagPipeline(RagConfig())
p.load()
golden = load_golden_set("data/golden_set.json")


def rank(item, rerank):
    res = p.search(item["query"], rerank=rerank, top_k=5)
    for i, r in enumerate(res):
        if _matches(r.chunk.id, item["relevant"]):
            return i + 1
    return None


print(f"{'без реранка':>11} | {'с реранком':>10} | запрос")
print("-" * 95)
for it in golden:
    a = rank(it, False)
    b = rank(it, True)
    flag = "   <-- изменилось" if a != b else ""
    print(f"{str(a):>11} | {str(b):>10} | {it['query']}{flag}")
