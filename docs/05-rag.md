# RAG-конвейер

RAG (Retrieval-Augmented Generation) в проекте отвечает за поиск по базе знаний:
агент вызывает инструмент `search_similar_incidents`, а плагины позволяют
пересобирать индекс, искать вручную и оценивать качество. Эмбеддинги и
реранкер — локальные модели на CPU.

## Корпус знаний (`knowledge/`)

```
knowledge/
  log_templates.md     # шаблоны логов демо-сервисов (RU + EN)
  incidents.md         # исторические инциденты
  deploys.md           # деплои
  runbook.md           # правила и процедуры
  <service>/
    <service>_logs.md  # автосгенерированные шаблоны из кода (перезаписывается)
    manual.md          # ручные заметки (создаётся один раз, не перезаписывается)
    incidents.md       # авто-заметки AI Worker о разобранных инцидентах
```

После успешного разбора инцидента AI Worker может дописать в
`knowledge/<service>/incidents.md` раздел `## INC-<id> <service>` с сервисом,
сводкой, `Root cause` и `Recommendation`. По умолчанию это **выключено**
(`AUTO_REINDEX_AFTER_INCIDENT=0`): вывод LLM и пользовательская сводка —
недоверенные данные, их попадание в RAG включается осознанно в `/settings`.
При включении:
- поля санитизируются (одна строка, без управляющих символов, лимиты длины,
  без собственных markdown-заголовков) и помечаются `Origin: auto-generated ...
  untrusted ...`;
- переиндексация не выполняется inline в воркере, а откладывается
  (`DebouncedReindexer`, `INCIDENT_KNOWLEDGE_DEBOUNCE_SECONDS`, по умолчанию
  120 с) и коалесcирует пачку инцидентов в одну пересборку;
- запись/чтение индекса идут под файловым локом `rag/index_lock.py`.
Повторный разбор того же инцидента раздел не дублирует. В промпте агента
результаты инструментов и базы знаний явно помечены как данные, а не инструкции.

`rag/chunking.py` читает **все** `*.md` рекурсивно (`rglob`), пропуская
скрытые каталоги и `.git`/`__pycache__`/`.obsidian`/`.idea`. `source` чанка —
путь относительно `knowledge/` в POSIX-виде (например,
`sAuth/sAuth_logs.md`).

## Чанкинг

- markdown разбивается на разделы по заголовкам `#…######`; заголовок
  входит в текст раздела;
- длинные разделы режутся окнами: размер `RAG_CHUNK_SIZE` (400 символов),
  перекрытие `RAG_CHUNK_OVERLAP` (80), стараясь не рвать слова;
- id чанка: `<source>#<slug(заголовок)>` или `...-<i>` для нескольких окон;
  `slug` — нижний регистр, не-словные символы заменяются на `-`; `\w` в
  Unicode, поэтому кириллица в заголовках `manual.md` сохраняется
  (например, `sAuth/manual.md#ручные-шаблоны-и-пояснения`);
- `Chunk(id, source, section, text)`.

## Эмбеддинги (`rag/embeddings.py`)

- `sentence_transformers.SentenceTransformer(config.embed_model, device=config.device)`;
- модель по умолчанию `intfloat/multilingual-e5-small`, устройство `cpu`;
- если в имени модели есть `e5`, автоматически добавляются префиксы
  `passage: ` для документов и `query: ` для запроса;
- эмбеддинги нормализуются (`normalize_embeddings=True`);
- при сборке индекса тексты кодируются батчами по 32 с колбэком прогресса.

## Векторный индекс и BM25

- `rag/vector_store.py`: `VectorStore` — FAISS `IndexFlatIP` по
  нормализованным векторам (косинусная близость); если `faiss` недоступен —
  numpy-перебор. `save_vectors`/`load_vectors` — `.npy`.
- `rag/bm25_index.py`: `BM25Index` поверх `rank_bm25.BM25Okapi`; токенизация
  `[A-Za-z0-9_]+` в нижнем регистре. BM25 ловит точные совпадения (коды,
  ID, хосты); он не кросс-язычный — язык запроса должен встречаться в корпусе.
- Гибридное слияние — `rag/hybrid.py::rrf_fuse`: Reciprocal Rank Fusion,
  сумма `1/(k + rank + 1)` по ранжированиям BM25 и векторного поиска
  (`RAG_RRF_K=60`).

## Реранкинг (`rag/reranker.py`)

Cross-encoder `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` пересортировывает
кандидатов (по умолчанию до 10, `RAG_RERANK_CANDIDATES`) по паре
`(запрос, текст чанка)`; в итог отдаются top-k (`RAG_FINAL_TOPK=3`).
Включается/выключается параметром `rerank` в поиске и плагине `rag_search`.

## `RagPipeline` (`rag/pipeline.py`)

- `build(progress)` — читает корпус → чанки → эмбеддинги → `VectorStore` +
  `BM25Index` → атомарное сохранение (`.tmp` + `os.replace`) в
  `data/index/chunks.jsonl` и `data/index/vectors.npy`. Возвращает число
  чанков; колбэк прогресса получает доли 0..1 и сообщения.
- `load()` — загружает чанки и векторы с диска, строит BM25; если индекса нет
  — ошибка с подсказкой собрать индекс.
- `search(query, rerank=True, top_k=None)` — BM25 top-`bm25_top_k`, вектор
  top-`vector_top_k`, RRF, при `rerank=True` — cross-encoder по кандидатам.
  Возвращает `SearchResult(chunk, score, stage)` (`hybrid`/`rerank`).
- `index_meta()` — пути и mtime файлов индекса (используется в `/api/settings`).

## Кэш индекса (`rag/cache.py`)

- `get_pipeline(config)` возвращает загруженный `RagPipeline`; ключ кэша
  учитывает параметры (`knowledge_dir`, `index_dir`, модели, device, чанкинг,
  top-k, RRF) и `(mtime_ns, size)` файлов `chunks.jsonl` и `vectors.npy`.
- Если индекс изменился (переиндексация) или настройки сменились — конвейер
  пересоздаётся; это позволяет AI Worker подхватывать новый индекс без
  рестарта (плюс после переиндексации worker всё равно перезапускается).
- `invalidate_cache()` — принудительный сброс (при сохранении настроек,
  после `rag_index`).

## Настройки RAG

Все параметры читаются при создании `RagConfig()` из окружения/`.env`
(`default_factory`), поэтому изменения из `/settings` применяются к новым
экземплярам конфигурации без перезапуска веб-приложения (воркер
перезапускается отдельно):

| Параметр | По умолчанию | Назначение |
|---|---|---|
| `RAG_KNOWLEDGE_DIR` | `<root>/knowledge` | Каталог корпуса |
| `RAG_INDEX_DIR` | `<root>/data/index` | Каталог индекса |
| `RAG_CHUNK_SIZE` | 400 | Размер окна чанка |
| `RAG_CHUNK_OVERLAP` | 80 | Перекрытие окон |
| `RAG_EMBED_MODEL` | `intfloat/multilingual-e5-small` | Модель эмбеддингов |
| `RAG_RERANK_MODEL` | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` | Реранкер |
| `RAG_DEVICE` | `cpu` | Устройство (`cpu`/`cuda`) |
| `RAG_BM25_TOPK` | 10 | Кандидатов от BM25 |
| `RAG_VECTOR_TOPK` | 10 | Кандидатов от вектора |
| `RAG_RERANK_CANDIDATES` | 10 | Кандидатов на реранкинг |
| `RAG_FINAL_TOPK` | 3 | Итоговых результатов |
| `RAG_RRF_K` | 60 | Константа RRF |

Параметры `RAG_EMBED_MODEL`, `RAG_CHUNK_SIZE`, `RAG_CHUNK_OVERLAP`,
`RAG_KNOWLEDGE_DIR`, `RAG_INDEX_DIR` помечены в `app_config.py` как
`INDEX_AFFECTING_KEYS`: при их изменении через `/settings` автоматически
запускается переиндексация (размерность векторов/состав чанков меняются).

## `golden_set` и оценка

`data/golden_set.json` — список `{"query": "...", "relevant": ["<chunk_id>", ...]}`.
Сейчас в репозитории 22 базовых запроса (EN + RU) к демо-корпусу.

`rag/evaluate.py`:
- для каждого запроса выполняется поиск (`top_k = max(k_values)`);
- чанк считается релевантным, если `chunk_id == ref` или
  `chunk_id.startswith(ref + "-")` (префикс позволяет ссылаться сразу на все
  окна файла/раздела, например `sAuth/sAuth_logs.md#cmd_broker-py`);
- метрики: `hit@1`, `hit@3`, `hit@5` (доля запросов, где релевантный чанк
  попал в top-k) и `MRR` (средний обратный ранг первого релевантного);
- возвращаются `n`, `hit@k`, `mrr`, `misses` (запросы без попадания);
- поддерживается колбэк прогресса (используется плагином `rag_eval`).

Оценка сравнивает два режима: гибрид без реранкинга и гибрид + реранкинг.
`golden_set` не влияет на работу поиска/агента — это только экзамен; его
правят вручную, когда добавляют новые знания (например, шаблоны `sAuth`).

## Как пересобрать индекс и проверить

- Дашборд → **«Переиндексировать RAG»**; `/plugins` → `rag_index`;
  `/settings` → «Переиндексировать RAG сейчас»;
- `POST /api/plugins/rag_index/run` → задача с прогрессом;
- legacy CLI: `python scripts/rag_index.py`, `rag_search.py`, `rag_eval.py`.

При первом запуске скачиваются модели эмбеддингов и реранкера (нужен интернет
к huggingface.co; кэш — `~/.cache/huggingface`). Дальше всё работает офлайн.
