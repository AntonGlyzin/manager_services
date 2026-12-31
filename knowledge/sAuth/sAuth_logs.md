# sAuth — шаблоны логов (автосгенерировано)

- Источник: `C:\git\esm-server\copy-server\server\sAuth`
- Тип логирования: `python_logging`
- Файлов просканировано: 51
- Шаблонов найдено: 68
- Пропущено динамических сообщений: 15
- Сгенерировано: 2026-12-28 14:08:46

## auth/manager.py

- **INFO** `Using '{auth_type}' strategy authentication` — строка 252

## auth/strategy.py

- **INFO** `ext_users: {ext_users}` — строка 236
- **DEBUG** `auth result: {result}` — строка 265
- **DEBUG** `Refresh result: {resp}` — строка 289
- **DEBUG** `Get user data result: {resp}` — строка 304
- **INFO** `Get users data result: {resp}` — строка 328
- **ERROR** `Error read users: {e}` — строка 331
- **DEBUG** `Revoke result: {resp}` — строка 361

## cmd_broker.py

- **ERROR** `{self.__class_name}: error in the consumers when processing the task. Error context: <{e}>` — строка 157
- **WARNING** `{self.__class_name}: worker queue is full, task {task.type_task.value} for client {id_client} dropped` — строка 170
- **DEBUG** `To {module} send backend request: {request.get('req')} (key {request_key}) from client '{id_client}'({host})` — строка 310
- **INFO** `Processing from %s` — строка 339
- **ERROR** `Error in process backend reply {reply}: {e}` — строка 347
- **ERROR** `Poller error: {e}` — строка 357
- **ERROR** `{self.__class_name}: ZMQ error: {e}` — строка 372
- **ERROR** `{self.__class_name}: Unexpected error while receiving: {e}` — строка 375
- **ERROR** `{self.__class_name}: error in main loop: {e}` — строка 385
- **WARNING** `{self.__class_name}: run() stopped` — строка 387
- **INFO** `From client '{requester_name}' received request '{request.get('req')}' (key {request_key})` — строка 406
- **DEBUG** `Request: %s` — строка 407, повторов: 2
- **ERROR** `{self.__class_name}: error handling frontend request {message}: {e}` — строка 418
- **INFO** `From service '{requester_name}': received request {request.get('req')} (key {request_key})` — строка 425
- **ERROR** `{self.__class_name}: error handling server frontend request {message}: {e}` — строка 433
- **INFO** `From service '{base64.b64decode(id_server).decode()}': received reply {reply.get('rep')} (key {reply_key})` — строка 442
- **DEBUG** `Reply: %s` — строка 443
- **ERROR** `{self.__class_name}: error handling backend reply {message} from {id_server}: {e}` — строка 454
- **ERROR** `{self.__class_name}: error sending to {id_server} request {request} : {e}` — строка 481
- **ERROR** `{self.__class_name}: error sending message to client '{id_client}': {e}` — строка 491
- **ERROR** `{self.__class_name}: error sending message to service {id_client}: {e}` — строка 501
- **ERROR** `Error parse getObservedObjectsIds reply {reply}` — строка 559
- **DEBUG** `To client {id_client} send reply: {cmd_name} (key {reply_key}) - status='{status}'` — строка 567
- **ERROR** `Error get subject. Subject with guid %s not exists` — строка 590
- **WARNING** `Client: {id_client} - Unconfirmed ping request: {mask_secret(request)}` — строка 633
- **DEBUG** `To client {id_client} send reply: {reply.get('rep') or request.get('req')} (key {request_key}) - status='{status}'` — строка 641
- **ERROR** `Error get session after auth` — строка 649
- **ERROR** `Failed to get equipment common structures: {type(error)} - {error}` — строка 668

## cmd_manager.py

- **ERROR** `error parsing request %s %s` — строка 89
- **ERROR** `error processing request %s` — строка 99
- **ERROR** `undefRequest %s` — строка 108
- **ERROR** `Auth by login password error with data: login={req_data.login}, password={req_data.password}, workstation={req_data.apmid}` — строка 171

## main.py

- **INFO** `Connect to %s on %s` — строка 70
- **INFO** `sAuth already run` — строка 111
- **INFO** `Start sAuth` — строка 164
- **DEBUG** `Cannot connect to DB: %s` — строка 181
- **INFO** `sAuth successfully started` — строка 262
- **INFO** `bye!` — строка 266
- **ERROR** `main execution critical error` — строка 269

## my_console.py

- **INFO** `undefined command %s` — строка 36
- **ERROR** `console cmd error: %s` — строка 41
- **ERROR** `console input not working` — строка 43

## notify_pull.py

- **ERROR** `err recv notif from srv` — строка 45

## notify_server.py

- **ERROR** `Error in notify server parse event: {e}` — строка 100
- **ERROR** `Incorrect data received for notifying` — строка 113
- **ERROR** `Error in notify server run: {e}` — строка 122

## operator_register.py

- **ERROR** `Table '%s' already exists.` — строка 99, повторов: 2
- **INFO** `Drop table %s` — строка 144
- **INFO** `OperatorRegister: new table '%s'` — строка 161, повторов: 2
- **ERROR** `Error in push request: %s, %s, %s, %s, %s, %s` — строка 175
- **ERROR** `Error in push reply: %s, %s, %s, %s, %s, %s, %s, %s` — строка 201
- **ERROR** `Can't push backend reply` — строка 213

## operator_right_checker.py

- **ERROR** `Error checking rights` — строка 97

## opright_manager.py

- **ERROR** `Error in obs obj type rights. Type with guid %s not exists` — строка 168
- **ERROR** `Error in obs obj type rights. Type with id %s not exists` — строка 174
- **ERROR** `Error in obs obj rights. Obs obj with guid %s not exists` — строка 190
- **ERROR** `Error in obs obj rights. Obs obj with id %s not exists` — строка 196
- **DEBUG** `Delete right for obs obj id %s from opright %s` — строка 210
- **DEBUG** `Delete right for obs obj type id %s from opright %s` — строка 228
- **ERROR** `Operator with id %s not exists` — строка 262
