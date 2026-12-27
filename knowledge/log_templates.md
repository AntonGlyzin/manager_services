# Log templates

Known log patterns emitted by each service, and what they mean. This is the
knowledge base the on-call agent searches instead of raw log noise.

Services log in **mixed languages** (RU + EN): the level token is always English
(INFO/WARNING/ERROR), the message text may be Russian or English. Both variants
are documented below so lexical search (BM25) works in either language.

## auth-service — login and tokens

English:
- `user=<id> authenticated via access token` — INFO, successful login.
- `token refreshed for user=<id>` — INFO, refresh token rotated successfully.
- `failed login for user=<id>: bad password` — WARNING, credential mismatch.
- `access token near expiry for user=<id>` — WARNING, token TTL is low.
- `invalid JWT signature for user=<id>` — ERROR, token tampered with or signed
  with the wrong key.

Русские варианты:
- `пользователь <id> вошёл в систему` — INFO, успешный вход.
- `неудачная попытка входа для пользователя <id>: неверный пароль` — WARNING,
  пароль не совпал.
- `неверная подпись JWT для пользователя <id>` — ERROR, токен подделан или
  подписан неправильным ключом.

## orders-service — order lifecycle

English:
- `order <id> created for user=<id>` — INFO, checkout started.
- `order <id> shipped` — INFO, order fulfilled.
- `order <id> payment pending > <ms>ms` — WARNING, payment is slow.
- `order <id> cancelled by user=<id>` — WARNING, user cancelled the order.
- `order <id> failed: db timeout on <host>` — ERROR, the database did not
  answer in time while reading or writing the order.

Русские варианты:
- `заказ <id> создан для пользователя <id>` — INFO, оформление заказа начато.
- `заказ <id> ожидает оплату дольше <ms>мс` — WARNING, оплата идёт медленно.
- `заказ <id> не создан: таймаут базы данных на <host>` — ERROR, база данных
  не ответила вовремя при чтении или записи заказа.

## payments-service — payments and refunds

English:
- `payment captured for order <id>` — INFO, money collected.
- `refund issued for order <id>` — INFO, refund completed.
- `card declined for order <id>` — WARNING, the issuer rejected the card.
- `payment gateway timeout on <host> for order <id>` — ERROR, the external
  payment gateway did not respond.

Русские варианты:
- `платёж по заказу <id> проведён` — INFO, деньги списаны.
- `карта отклонена для заказа <id>` — WARNING, банк отклонил карту.
- `таймаут платёжного шлюза на <host> для заказа <id>` — ERROR, внешний
  платёжный шлюз не ответил.

## notifications-service — email and push

English:
- `email queued for user=<id>` — INFO, message handed to the queue.
- `push notification sent to user=<id>` — INFO, push delivered.
- `smtp retry for user=<id>, queue=<n>` — WARNING, SMTP delivery retried,
  the queue is backing up.
- `smtp connection refused on <host>` — ERROR, the mail relay refused the
  connection.

Русские варианты:
- `письмо поставлено в очередь для пользователя <id>` — INFO, письмо отдано
  в очередь.
- `повторная отправка письма для пользователя <id>, очередь=<n>` — WARNING,
  доставка письма повторяется, очередь растёт.
- `SMTP-сервер отклонил подключение на <host>` — ERROR, почтовый релей отказал
  в подключении.

## reports-service — report generation

English:
- `report <id> generated in <ms>ms` — INFO, report finished.
- `cache warmed, queue=<n>` — INFO, cache pre-filled.
- `slow query on <host>: <ms>ms` — WARNING, a report query is slow.
- The service also crashes on purpose with `report worker out of memory`
  (CRITICAL), which pm2 then restarts.

Русские варианты:
- `отчёт <id> сформирован за <ms>мс` — INFO, отчёт готов.
- `медленный запрос на <host>: <ms>мс` — WARNING, запрос отчёта выполняется
  долго.
