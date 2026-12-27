"""reports-service — генерация отчётов (демо).

Сервис также имитирует редкий фатальный сбой, чтобы проверить, что pm2
перезапускает упавший процесс (autorestart), а сам сбой виден в логах
структурированными записями CRITICAL/ERROR.
"""

from _base import run_forever

# Взвешенные сценарии лога: (вес, уровень, шаблон сообщения).
# Текст намеренно смешан (RU + EN) — как в реальных сервисах.
SCENARIOS = [
    # --- английские ---
    (6, "INFO", "report {oid} generated in {ms}ms"),
    (3, "INFO", "cache warmed, queue={queue}"),
    (2, "WARNING", "slow query on {host}: {ms}ms"),
    # --- русские ---
    (3, "INFO", "отчёт {oid} сформирован за {ms}мс"),
    (2, "WARNING", "медленный запрос на {host}: {ms}мс"),
]

if __name__ == "__main__":
    run_forever(SCENARIOS, crash_prob=0.02, crash_msg="report worker out of memory")
