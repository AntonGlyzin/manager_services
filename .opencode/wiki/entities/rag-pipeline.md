---
title: RAG-конвейер
tags: [rag, retrieval, entity]
sourceRefs: [rag/pipeline.py, rag/chunking.py, rag/embeddings.py, rag/hybrid.py, rag/reranker.py, knowledge/incidents.md, data/golden_set.json]
lastReviewed: 2026-12-27
---

# RAG-конвейер (`rag/`)

Модуль Недели 2. Индексирует **знания** (шаблоны логов, исторические инциденты,
деплои, правила), а не сырые логи — п.6 архитектурного решения. Индекс строит и
держит именно этот слой (в будущем — AI Worker); FastAPI ходит не в индекс
напрямую, а к результатам воркера.

## Цепочка

```
knowledge/*.md → чанкинг по разделам (~400, перекрытие ~80)
→ эмбеддинги e5 (префиксы query:/passage:)
→ гибридный поиск BM25 + вектор, слияние RRF
→ реранкинг cross-encoder'ом (~10 кандидатов → top-3)
→ оценка на golden set (hit rate @ k, MRR)
```

## Модули

| Файл | Роль |
|---|---|
| `config.py` | `RagConfig` — параметры, переопределяются переменными окружения |
| `chunking.py` | режем markdown по `#`-разделам, длинные — на окна с перекрытием |
| `embeddings.py` | `multilingual-e5-small`, автоматические префиксы `query:`/`passage:` |
| `vector_store.py` | `faiss.IndexFlatIP` (косинус), fallback на numpy-перебор |
| `bm25_index.py` | `rank_bm25.BM25Okapi`, токенизация по словам |
| `hybrid.py` | `rrf_fuse` — Reciprocal Rank Fusion |
| `reranker.py` | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` |
| `pipeline.py` | `RagPipeline.build()/load()/search()` |
| `evaluate.py` | `evaluate()` — hit rate @ k и MRR |

## Идентификаторы чанков

`<source>#<section-slug>` (например, `incidents.md#inc-1001-auth-brute-force`).
Если раздел разрезан на окна, добавляется суффикс `-0`, `-1`. Golden set
ссылается на базовый id, а сопоставление в `evaluate._matches` допускает
суффикс.

## CLI

- `python scripts/rag_index.py` — собрать индекс.
- `python scripts/rag_search.py "<запрос>" [--no-rerank]` — поиск.
- `python scripts/rag_eval.py` — сравнить гибрид и гибрид+реранкинг.

## Смешанные языки в логах

Сервисы пишут логи на **смеси RU + EN**: уровень (`INFO/WARNING/ERROR`) всегда
английский (структурный токен), текст сообщения — русский или английский.
Поэтому:

- В `knowledge/log_templates.md` документированы **оба** варианта шаблонов —
  иначе BM25 (лексический поиск) не найдёт русские слова.
- `data/golden_set.json` содержит и английские, и русские запросы.
- Вектор (e5) и реранкер (mmarco) мультиязычные и тянут кросс-язык, но **BM25
  кросс-язык не умеет** — поэтому корпус обязан содержать токены нужного языка.
  Проверено: русский запрос к чисто английскому корпусу давал 0 совпадений BM25
  (см. `scripts/_lang_check.py`).

Правило: язык реальных запросов должен присутствовать в корпусе.

См. также: [[concepts/hybrid-retrieval-reranking]], [[entities/supervisor-layer]].
