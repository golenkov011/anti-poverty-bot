# G327 — покрытие пользовательских writers и гонки фоновых workers

Дата: 28.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Тип изменения: статический аудит и документация. Код, тесты, схема БД, production и внешние сервисы не изменялись.

## 1. Методика и ограничения

Проверены актуальные `bot.py`, `commercial.py`, `commercial_storage.py`, `storage.py` и AI/reminder участки. Выполнен поиск Python-функций, содержащих SQL DML (`INSERT`, `UPDATE`, `DELETE`) и сверка основных вызывающих handlers. Это ручной source-level inventory, не AST call-graph и не доказательство отсутствия косвенных вызовов.

Проверенные blob SHA:
- `bot.py`: `18057f282779b09f4dee41a8a7f896c329f1f01d`
- `commercial.py`: `948ea988934975843c8b161efb2c98e0650be6ab`
- `commercial_storage.py`: `209d2aaf2858d81439527bbad030ef3b50dc667`
- `storage.py`: `c09a051b452123071991cea517d53b124185d91b`

## 2. Writer inventory по доменам

### 2.1. Диагностика и профиль

`storage.py`:
- `_save_user_record` / `save_user`: запись ответов и профиля;
- `complete_diagnostic`: завершение диагностики и очистка progress;
- `save_progress`: UPSERT текущего шага и ответов;
- `delete_progress`: удаление незавершённого progress;
- `delete_user`: удаление профиля и progress.

`commercial_storage.py`:
- `finalize_diagnostic`: удаление progress, запись financial snapshot, обновление плана/задач и reminder state;
- `record_financial_snapshot`: отдельная запись снимка.

Требование: все пользовательские записи/изменения профиля, прогресса и финансовых снимков должны использовать user-data UoW с актуальным consent и тем же fence, что revoke/delete. Чтение consent перед вызовом storage-функции в handler не является атомарной защитой.

### 2.2. Планы, задачи и напоминания

`commercial_storage.py`:
- `add_plan_tasks`, `complete_task`, `reschedule_task`, `carry_forward_archived_task`;
- `rebalance_overdue_tasks` и внутренний `_rebalance_overdue_tasks_in_transaction`;
- `set_reminders`, `set_reminder_interval_hours`, `set_reminder_timezone`, `set_reminder_daily_time`;
- `advance_reminder`, `advance_task_reminder`.

Эти функции пишут пользовательские планы, статусы задач, расписания и напоминания через собственные `get_db()` транзакции. В проверенных функциях не обнаружен общий authorization fence. Вызовы /done, /reschedule, /carry_task, настройки напоминаний и постоплатная генерация плана должны быть перенесены на fenced UoW, а не только дополнены handler-check.

Особый приоритет: `add_plan_tasks` после оплаты Premium. G324 описывает гонку, при которой профиль уже прочитан, revoke успел удалить данные, но отдельная запись плана всё ещё видит сохранённый платёж и активную подписку.

### 2.3. Расходы

- `save_expense_breakdown` записывает пользовательскую разбивку;
- `delete_expense_breakdown` удаляет её по запросу;
- `get_expense_breakdown` может лениво удалить истёкшую запись;
- `cleanup_expired_expense_breakdowns` выполняет глобальную очистку истёкших записей.

Запись разбивки должна проверять consent внутри той же fenced транзакции. Пользовательское удаление должно быть доступно даже после revoke и не требовать действующего consent. Автоматическая очистка по сроку хранения является отдельной maintenance-операцией и не должна открывать доступ к новым данным.

### 2.4. AI consent, квоты и request ledger

- `set_ai_consent` / `revoke_ai_consent`;
- `begin_ai_request`, `reserve_ai_request`, `consume_ai_quota`;
- `_finish_ai_request`, `settle_ai_request`, `record_ai_cost`;
- `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation`, `reconcile_ai_request`.

Эти операции используют свои DB-транзакции и не связаны с текущим AuthorizationFence UoW. Нельзя просто добавить общий `dispatch_blocked` к `AI_REVOKE`: это может заблокировать PAYMENT/CANCELLATION/REFUND, см. G326.

Требуется отдельный AI request fence/generation:
- revoke запрещает новые reservations;
- in-flight request получает отменённую/устаревшую generation;
- после ответа провайдера результат повторно проверяет generation/consent до доставки пользователю;
- settlement финансового расхода и audit evidence сохраняются даже если пользователь отозвал AI consent;
- удаление продуктовых AI данных не должно уничтожать evidence незавершённого внешнего запроса до его безопасного settlement/reconciliation.

### 2.5. Payment и external evidence — отдельный домен

`commercial_storage.py` содержит legacy/payment functions: `create_payment_intent`, `activate_subscription`, recovery confirmations, Telegram event inbox, subscription chain, refund helpers и payment reconciliation.

Не переносить их механически в product-data UoW. Для payment paths сохраняется отдельный узкий payment UoW и его lock order: authorization fence -> payment scope -> operation/ledger. Но нужно отдельно проверить legacy helpers, которые продолжают использовать `payment_user_locks` без общего authorization fence. `payment_user_locks` не является заменой authorization fence.

Платёжные ledger, ExternalOperation, provider receipts и необходимые recovery/audit evidence не должны удаляться при privacy revoke/account delete без отдельного retention decision.

## 3. Background worker races

### 3.1. Daily reminder worker

`commercial.py::reminder_worker`:
1. получает список due reminders;
2. проверяет privacy consent;
3. проверяет подписку;
4. повторно проверяет due status;
5. вызывает Telegram `send_message`;
6. отдельно сдвигает расписание.

Повторная проверка полезна, но между последней проверкой и Telegram API остаётся окно: revoke может завершиться после проверки и до отправки. DB fence сам по себе не может атомарно включить внешний Telegram API в ту же транзакцию.

Кроме того, daily reminder exception handler всё ещё вызывает `advance_reminder` независимо от того, дошёл ли процесс до попытки `send_message`. Это ранее подтверждённый retry/backoff дефект: временная ошибка consent/subscription/due-check может сдвинуть расписание, хотя отправка не предпринималась.

### 3.2. Task reminder worker

Для task reminders есть `delivery_attempted`; расписание сдвигается только после попытки отправки. Это лучше защищает retry при ошибке до Telegram-вызова. Но окно revoke-vs-send между последним consent-check и Telegram API остаётся.

### 3.3. Требуемая модель внешней доставки

Для напоминаний нужна отдельная durable dispatch protocol:
- reservation/claim reminder dispatch в DB с generation/version и коротким lease;
- перед внешним вызовом — подтверждение актуального fence/generation;
- revoke увеличивает generation и закрывает дальнейшие dispatch;
- worker перед send должен убедиться, что lease/generation ещё актуальны;
- если revoke произошёл после последней проверки, нельзя обещать абсолютную атомарность Telegram send. Нужна чёткая семантика: уже начатая отправка может завершиться, но новые отправки после revoke запрещены; это должно быть отражено в UX/политике и тестах;
- после send attempt запись delivery outcome/backoff должна быть отдельной от проверки eligibility.

Не удерживать SQLite/PG транзакцию во время сетевого вызова Telegram.

## 4. Приоритетный порядок переноса writers

1. **Fence bootstrap + privacy consent/revoke/delete UoW** — G325/G326.
2. **Diagnostic core:** `save_progress`, `save_user`, `complete_diagnostic`, `finalize_diagnostic`, snapshots.
3. **Premium plan:** `add_plan_tasks` и post-payment plan recovery.
4. **Paid product writers:** tasks, schedule history, carry-forward, reminder settings.
5. **Expense breakdown:** save/delete/expiry semantics.
6. **AI scoped fence/request generation:** consent, reserve, provider dispatch, delivery, settlement.
7. **Reminder dispatch protocol:** daily and task reminders, preserving retry/backoff behavior.
8. **Payment legacy audit:** отдельно проверить все функции, использующие `payment_user_locks`, и не допустить обход payment UoW.
9. **Full regression suite** + two-connection SQLite concurrency tests; затем PostgreSQL-specific suite, прежде чем менять production backend.

## 5. Не делать

- Не добавлять consent-check только в handlers, оставляя storage writes независимыми.
- Не удалять payment/recovery evidence ради простого удаления всех строк пользователя.
- Не использовать один глобальный AI_REVOKE boolean без согласованной scope semantics.
- Не держать транзакцию открытой во время Telegram/AI network call.
- Не заявлять, что Telegram send можно отменить атомарно после начала внешнего вызова.
- Не менять DDL, миграции, production, Neon, Infrlo, Telegram API или deployment в рамках этого аудита.

## 6. Проверки

- Статический inventory DML функций выполнен по актуальным source blobs.
- Это не AST call graph и не runtime тест.
- Тесты не запускались: Actions quota исчерпана до 01.01.2027, локальный clone ранее не удавался из-за DNS.
- Ни одна запись в БД, миграция, deployment или внешний API вызов не выполнялись.
