"""orders-service — жизненный цикл заказа (демо)."""

from _base import run_forever

# Взвешенные сценарии лога: (вес, уровень, шаблон сообщения).
# Текст намеренно смешан (RU + EN) — как в реальных сервисах.
SCENARIOS = [
    # --- английские ---
    (6, "INFO", "order {oid} created for user={uid}"),
    (3, "INFO", "order {oid} shipped"),
    (2, "WARNING", "order {oid} payment pending > {ms}ms"),
    (1, "WARNING", "order {oid} cancelled by user={uid}"),
    (1, "ERROR", "order {oid} failed: db timeout on {host}"),
    # --- русские ---
    (3, "INFO", "заказ {oid} создан для пользователя {uid}"),
    (2, "WARNING", "заказ {oid} ожидает оплату дольше {ms}мс"),
    (1, "ERROR", "заказ {oid} не создан: таймаут базы данных на {host}"),
]

if __name__ == "__main__":
    run_forever(SCENARIOS)
