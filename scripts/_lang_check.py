"""Проверка: как ведёт себя гибридный поиск, когда запрос на русском,
а корпус (knowledge/) — на английском. Временный диагностический скрипт."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
for s in (sys.stdout, sys.stderr):
    try:
        s.reconfigure(encoding="utf-8")
    except Exception:
        pass

from rag.config import RagConfig
from rag.pipeline import RagPipeline

p = RagPipeline(RagConfig())
p.load()

# русские запросы + ожидаемый правильный чанк (в корпусе он на английском)
CASES = [
    ("пользователи не могут войти, много предупреждений о неверном пароле",
     "incidents.md#inc-1001-auth-brute-force"),
    ("таймаут платёжного шлюза, заказы зависли в ожидании оплаты",
     "incidents.md#inc-1002-payments-gateway-timeout"),
    ("что делать при перезапуске воркера из-за нехватки памяти",
     "runbook.md#response-worker-oom-restart"),
    ("какая серьёзность у полного отказа сервиса",
     "runbook.md#severity-levels"),
]

for q, ref in CASES:
    bm25 = p._bm25.search(q, 10)          # лексический поиск (точные слова)
    res = p.search(q, rerank=True, top_k=3)  # весь конвейер
    top_ids = [r.chunk.id for r in res]
    hit = "OK" if any(c == ref or c.startswith(ref + "-") for c in top_ids) else "ПРОМАХ"
    print(f"\nзапрос: {q}")
    print(f"  ожидалось: {ref}")
    print(f"  BM25 нашёл чанков с совпадением слов: {len(bm25)}  <-- ключевой момент")
    print(f"  итог (вектор+BM25+реранк): {hit}")
    for i, r in enumerate(res, 1):
        print(f"     {i}. {r.chunk.id}")
