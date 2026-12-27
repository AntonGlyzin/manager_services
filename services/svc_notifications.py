"""notifications-service — доставка email/push (демо)."""

from _base import run_forever

# Взвешенные сценарии лога: (вес, уровень, шаблон сообщения).
# Текст намеренно смешан (RU + EN) — как в реальных сервисах.
SCENARIOS = [
    # --- английские ---
    (6, "INFO", "email queued for user={uid}"),
    (3, "INFO", "push notification sent to user={uid}"),
    (2, "WARNING", "smtp retry for user={uid}, queue={queue}"),
    (1, "ERROR", "smtp connection refused on {host}"),
    # --- русские ---
    (3, "INFO", "письмо поставлено в очередь для пользователя {uid}"),
    (2, "WARNING", "повторная отправка письма для пользователя {uid}, очередь={queue}"),
    (1, "ERROR", "SMTP-сервер отклонил подключение на {host}"),
]

if __name__ == "__main__":
    run_forever(SCENARIOS)
