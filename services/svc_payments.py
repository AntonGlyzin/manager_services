"""payments-service — платежи и возвраты (демо)."""

from _base import run_forever

# Взвешенные сценарии лога: (вес, уровень, шаблон сообщения).
# Текст намеренно смешан (RU + EN) — как в реальных сервисах.
SCENARIOS = [
    # --- английские ---
    (6, "INFO", "payment captured for order {oid}"),
    (2, "INFO", "refund issued for order {oid}"),
    (2, "WARNING", "card declined for order {oid}"),
    (1, "ERROR", "payment gateway timeout on {host} for order {oid}"),
    # --- русские ---
    (3, "INFO", "платёж по заказу {oid} проведён"),
    (2, "WARNING", "карта отклонена для заказа {oid}"),
    (1, "ERROR", "таймаут платёжного шлюза на {host} для заказа {oid}"),
]

if __name__ == "__main__":
    run_forever(SCENARIOS)
