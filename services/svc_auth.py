"""auth-service — логин и жизненный цикл токенов (демо)."""

from _base import run_forever

# Взвешенные сценарии лога: (вес, уровень, шаблон сообщения).
# Уровень всегда по-английски (INFO/WARNING/ERROR — это структурный токен),
# а текст сообщения намеренно смешан (RU + EN), как бывает в реальных сервисах.
SCENARIOS = [
    # --- английские ---
    (6, "INFO", "user={uid} authenticated via access token"),
    (3, "INFO", "token refreshed for user={uid}"),
    (2, "WARNING", "failed login for user={uid}: bad password"),
    (2, "WARNING", "access token near expiry for user={uid}"),
    (1, "ERROR", "invalid JWT signature for user={uid}"),
    # --- русские ---
    (3, "INFO", "пользователь {uid} вошёл в систему"),
    (2, "WARNING", "неудачная попытка входа для пользователя {uid}: неверный пароль"),
    (1, "ERROR", "неверная подпись JWT для пользователя {uid}"),
]

if __name__ == "__main__":
    run_forever(SCENARIOS)
