---
title: Локальная LLM — llama.cpp + Vulkan
tags: [ai, llm, llama-server, concept]
sourceRefs: [ai/llm.py, ai/config.py, scripts/start_llm.ps1]
lastReviewed: 2026-12-27
---

# Локальная LLM — llama.cpp + Vulkan

Решение п.8: полностью локально, без API-ключей. На AMD/Windows (RX 580,
gfx803) ROCm не поддерживается, а PyTorch не даёт GPU-ускорения — поэтому
берём прямой `llama-server` + Vulkan.

## Модель

`qwen2.5-3b-instruct-q4_k_m.gguf` (~1.9 ГБ), квант Q4_K_M — влезает в 4 ГБ VRAM.
Пути по умолчанию относительные от корня приложения: бинарь
`tools/llama.cpp/llama-server.exe` (ставится `scripts/install_tools.py`) и
модель `models/qwen2.5-3b-instruct-q4_k_m.gguf`.

## API

OpenAI-совместимый на `http://127.0.0.1:8080/v1` — код общается с моделью как с
обычным HTTP-эндпоинтом. Клиент — `ai/llm.py` (`openai.OpenAI(base_url=...)`).
Поддерживается `tools` / `tool_choice` (function calling).

## Запуск

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_llm.ps1   # :8080, -ngl 99, -c 4096
powershell -ExecutionPolicy Bypass -File scripts\stop_llm.ps1
```

`start_llm.ps1` стартует `llama-server` в фоне, пишет логи в
`logs/llama-server.*.log` и ждёт `/health == 200`. Пути к бинарю/модели можно
переопределить (`-Server`, `-ModelPath` или env `LLAMA_SERVER_BIN`,
`LLAMA_MODEL_PATH`).

## Переменные окружения (`ai/config.py`)

- `LLM_BASE_URL` (по умолчанию `http://127.0.0.1:8080/v1`), `LLM_MODEL`
  (`qwen2.5-3b-instruct`), `LLM_TIMEOUT` (120 с), `LLM_MAX_STEPS` (6);
- `LLM_CIRCUIT_THRESHOLD` / `LLM_CIRCUIT_COOLDOWN` — предохранитель;
- `ALLOW_RESTART` (0) — разрешить инструменту `restart_service` реальный рестарт.

См. также: [[entities/ai-worker]], [[concepts/agent-loop]].
