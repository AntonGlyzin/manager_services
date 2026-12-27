---
title: manager_services — Wiki
tags: [index]
sourceRefs: [README.md, ecosystem.config.js, rag/pipeline.py, ai/worker.py, AGENTS.md]
lastReviewed: 2026-12-27
---

# manager_services — Wiki

Каталог знаний по проекту «менеджер сервисов».

## Обзор
- [[architecture]] — архитектурное решение проекта (перенесено из `решение.txt`).
- [[entities/supervisor-layer]] — слой супервизора: pm2 + сбор логов + sitecustomize.
- [[entities/demo-services]] — пять демо-сервисов (auth/orders/payments/notifications/reports).
- [[entities/rag-pipeline]] — RAG-конвейер Недели 2 (чанки → поиск → реранкинг → оценка).
- [[entities/ai-worker]] — AI Worker и слой данных Недели 3 (SQLite + агент + LLM).
- [[entities/web-api]] — FastAPI-дашборд, REST API и SQLAdmin Недели 4.
- [[concepts/log-injection-sitecustomize]] — как plain-text-сервисы становятся JSONL без правки кода.
- [[concepts/process-supervision-pm2]] — почему pm2, а не supervisord, под Windows.
- [[concepts/rag-basics]] — RAG с нуля: зачем knowledge/, chunks.jsonl, golden set и что значат метрики.
- [[concepts/hybrid-retrieval-reranking]] — гибридный поиск (BM25 + вектор, RRF), реранкер и реранкинг.
- [[concepts/rag-language-choice]] — какой язык держать в корпусе, golden set и запросах.
- [[concepts/agent-loop]] — агентный цикл и инструменты (LLM решает, Python исполняет).
- [[concepts/local-llm-llama-server]] — локальная LLM: llama.cpp + Vulkan, Qwen2.5-3B Q4_K_M.
- [[concepts/service-observability]] — /health, /ready, /metrics, /stats и формат Prometheus.
