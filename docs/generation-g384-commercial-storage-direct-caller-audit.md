# G384 — аудит прямых вызовов commercial_storage и границ PostgreSQL runtime

Дата: 2026-12-28  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `063f562aaf74e3a40a4180cb016f85ed068432f2`  
Тип работы: read-only аудит исходного кода; без изменения runtime-кода, SQL, схемы и БД.

## 1. Цель и метод

Проверен фактический граф вызовов функций `commercial_storage.py` из runtime-модулей `commercial.py`, `bot.py` и `main.py`. Для каждой функции различались:
- фактический вызов после импорта, а не только наличие имени в import-блоке;
- прямой SQL через `get_db()` / `_execute()`;
- wrapper, использующий `UserData Unit of Work`;
- helper/delegator, передающий выполнение другой функции;
- startup-only и worker/reconciliation пути.

Дополнительно просмотрены импорты в сервисных модулях оплаты, возвратов, обновления/отмены подписок и reminder repository. В этих модулях прямых импортов из `commercial_storage` не обнаружено: соответствующие сценарии вызываются из `commercial.py`, а сервисы используют собственные репозитории/координаторы.

Это source-level inventory, а не доказательство полного runtime-покрытия: динамические вызовы, тестовые monkeypatch и внешние конфигурации не исполнялись.

## 2. Главный вывод

**PostgreSQL runtime с минимальными правами пока не готов.** В активных пользовательских, платёжных, административных и worker-путях остаются прямые обращения к `commercial_storage.py`, минующие новые purpose-bound USER_DATA capabilities. Одновременно `main.py` вызывает `init_db()` и `init_commercial_db()` при каждом старте. Поэтому выдавать runtime-роли DDL/ALTER/CREATE-права нельзя, но и просто отозвать такие права сейчас нельзя: запуск приложения всё ещё зависит от startup DDL и backfill.

G382 выявил startup-инициализацию; G384 подтверждает, что это не единственный источник конфликта. Даже после выделения startup migration runner прямые SQL-вызовы из активных путей сохранят широкую и пока неформализованную поверхность доступа.

## 3. Реально вызываемые прямые SQL-пути

Ниже приведены активные функции, которые в проверенной ветке вызываются из runtime-модулей и сами открывают DB-соединение / выполняют SQL. Таблицы указаны по SQL в теле функции; функции-помощники, чьи таблицы определяются вызываемым кодом, отмечены отдельно.

### 3.1. Пользовательские и subscription reads

| Функция | Вызывающий путь | Таблицы |
|---|---|---|
| `get_account_close_subscription_state` | `bot.py`, /delete_me после установки account-close fence | `subscriptions`, `telegram_subscription_chains` |
| `get_subscription` | `commercial.py`, тарифы и проверка текущего доступа | `subscriptions` |
| `get_subscription_for_cancellation` | `commercial.py`, пользовательский сценарий отмены | `subscriptions` |
| `get_payment_intent` | `commercial.py`, сверка Telegram Stars истории и recovery | `payment_intents` |
| `get_payment_by_charge_id` | `commercial.py`, обработка/сверка платежа | `payments`, `subscriptions` |
| `has_accepted_terms` | `commercial.py`, проверка принятия условий перед покупкой | `terms_acceptances` |
| `has_privacy_consent` | `bot.py` и `commercial.py`, проверки до финансовых сценариев | `privacy_acceptances` |

### 3.2. Напоминания и фоновый worker

Функции реально вызываются из `reminder_worker()` в `commercial.py`:

| Функция | Таблицы | Операция |
|---|---|---|
| `get_due_reminders` | `user_reminders` | SELECT кандидатов |
| `is_reminder_due` | `user_reminders` | повторная проверка срока |
| `advance_reminder` | `user_reminders` | SELECT настроек + UPDATE следующего срока |
| `get_due_task_reminder_candidates` | `task_reminders`, `action_tasks`, `user_reminders` | JOIN/SELECT идентификаторов |
| `advance_task_reminder` | `user_reminders`, `task_reminders`, `action_tasks` | SELECT настроек + UPDATE срока |

Также worker вызывает:
- `cleanup_expired_expense_breakdowns`: DELETE из `expense_breakdowns`;
- `get_task_reminder_delivery_snapshot`: UOW wrapper, не прямой SQL в вызывающей функции;
- `authorize_paid_followup_delivery` и `update_reminder_settings_uow`: capability/UOW wrappers.

**Оставшийся архитектурный риск:** выбор кандидатов, повторная проверка, Telegram send и сдвиг срока выполняются несколькими отдельными операциями. Долговечный claim/lease для reminder delivery отсутствует; G349 уже зафиксировал, что для него потребуется отдельное schema approval. Перевод прямых запросов в capability сам по себе не устранит race между несколькими worker-процессами.

### 3.3. Платёжная сверка и ручное восстановление

Активные прямые SQL-функции и их таблицы:

| Функция | Таблицы |
|---|---|
| `list_confirmed_payment_reviews` | `confirmed_payment_reviews` |
| `prepare_payment_recovery_confirmation` | `payments`, `subscriptions`, `payment_recovery_confirmations`, `confirmed_payment_reviews`, а также чтение связанной платёжной evidence |
| `claim_payment_recovery_confirmation` | `payment_recovery_confirmations` |
| `list_payment_recovery_confirmations` | `payment_recovery_confirmations` |
| `release_payment_recovery_confirmation` | `payment_recovery_confirmations`, `confirmed_payment_reviews` |
| `recover_confirmed_first_payment` | `payment_recovery_confirmations`, `payment_user_locks`, `subscriptions`, `payments`, `payment_intents`, `telegram_subscription_chains`, `confirmed_payment_reviews`, `telegram_payment_events` |
| `get_telegram_payment_event` | `telegram_payment_events` |
| `list_pending_telegram_payment_events` | `telegram_payment_events` |
| `list_telegram_subscription_chains` | `telegram_subscription_chains` |
| `get_telegram_subscription_chain` | `telegram_subscription_chains` |
| `prepare_payment_renewal_recovery_confirmation` | `payment_recovery_confirmations`, `confirmed_payment_reviews`, связанная payment/event evidence |
| `recover_confirmed_renewal_payment` | `payment_recovery_confirmations`, `payment_user_locks`, `subscriptions`, `telegram_subscription_chains`, `confirmed_payment_reviews`, `telegram_payment_events` |
| `has_unresolved_payment_activity` | `confirmed_payment_reviews`, `telegram_payment_events`, `payments` |
| `record_orphan_star_payment_for_refund` | `payment_user_locks`, `payments` |
| `reconcile_payment_event_as_processed` | `telegram_payment_events`, `payment_user_locks`, `confirmed_payment_reviews` |

Путь отмены subscription chain также остаётся прямым SQL:
- `prepare_chain_cancel_confirmation`: `telegram_subscription_chains`, `subscription_cancel_confirmations`;
- `claim_chain_cancel_confirmation`: `subscription_cancel_confirmations`;
- `finish_chain_cancel_confirmation`: `subscription_cancel_confirmations`.

Часть этих функций является административной сверкой/ручным восстановлением, но это всё равно активный runtime-код, а не тестовый или неиспользуемый остаток. Нельзя исключать их таблицы из runtime-доступа, пока не определены отдельная admin/reconciliation роль или purpose-bound capability и соответствующие call-site миграции.

### 3.4. AI reconciliation и операционные очереди

| Функция | Таблицы |
|---|---|
| `get_operational_queue_summary` | `telegram_payment_events`, `confirmed_payment_reviews`, `payments`, `payment_recovery_confirmations`, `subscription_cancel_confirmations`, `ai_requests`, `ai_request_reconciliation_confirmations`, `telegram_subscription_chains`, `payment_intents` |
| `list_unresolved_external_operations` | `external_operations` |
| `list_pending_ai_requests` | `ai_requests` |
| `prepare_ai_request_reconciliation` | `ai_requests`, `ai_request_reconciliation_confirmations` |
| `claim_ai_request_reconciliation` | `ai_request_reconciliation_confirmations` |
| `reconcile_ai_request` | `ai_requests`, `ai_request_reconciliation_confirmations`, `ai_usage` |

`settle_ai_request_by_id` и `fail_ai_request_by_id` фактически вызываются, но являются delegator-функциями к общей `_finish_ai_request()`. Их нельзя считать безопасными только потому, что SQL не находится непосредственно в теле wrapper: конечный write path должен быть включён в отдельную трассировку capability/table ownership.

### 3.5. Условия и privacy consent

- `accept_terms` записывает `terms_acceptances`;
- `has_accepted_terms` читает `terms_acceptances`;
- `has_privacy_consent` читает `privacy_acceptances`.

При этом `accept_privacy_consent` и `revoke_privacy_consent` уже используют USER_DATA lifecycle UOW. Получается смешанная модель: запись согласия идёт через UOW, но часть активных проверок читает таблицу напрямую. Эти проверки нужно свести к одному согласованному capability/read contract, особенно там, где consent check предшествует финансовому чтению или внешнему действию.

### 3.6. Прочие прямые операции

- `cleanup_expired_expense_breakdowns`: прямой DELETE из `expense_breakdowns` из worker.
- `get_operational_queue_summary`: динамический цикл по фиксированному allow-list таблиц и колонок; список таблиц приведён выше. Это не произвольный пользовательский SQL, но runtime-роль должна иметь SELECT на каждую таблицу очереди.

## 4. Уже переведённые на UOW/capability активные пути

Следующие функции вызываются в runtime, но их публичные wrappers используют USER_DATA UOW/capabilities, а не прямой `get_db()` SQL в своём теле:

- `begin_account_close`, `finalize_account_close`;
- `finalize_diagnostic`;
- `get_financial_snapshots_with_consent`;
- `get_tasks_with_consent`, `get_archived_open_tasks_with_consent`, `get_task_schedule_history_with_consent`, `get_plan_history_with_consent`;
- `get_task_reminder_delivery_snapshot`;
- `authorize_paid_followup_delivery`, `authorize_sensitive_data_delivery`;
- `get_reminder_settings_uow`, `update_reminder_settings_uow`;
- `save_expense_breakdown_uow`, `get_expense_breakdown_uow`, `delete_expense_breakdown_uow`;
- `accept_privacy_consent`, `revoke_privacy_consent`.

Эти wrappers — положительный результат G345–G357, но он не означает, что весь соответствующий домен уже переведён: соседние прямые функции по-прежнему вызываются в тех же сценариях.

## 5. Startup-only доступ: отдельный blocker

`main.py` при каждом обычном старте вызывает:
1. `storage.init_db()`;
2. `commercial_storage.init_commercial_db()`.

По G382, `init_commercial_db()` не ограничивается read-only readiness: она создаёт коммерческие таблицы/индексы, выполняет ALTER/compatibility work и data backfill. Поэтому текущий процесс смешивает:
- миграционные DDL-права;
- права backfill/update;
- пользовательские runtime операции;
- платёжные и административные reconciliation операции.

Правильная граница — отдельный вручную запускаемый migration/bootstrap процесс с собственным ограниченным набором прав; обычный bot runtime должен только проверять readiness и выполнять заранее инвентаризированные операции. G384 не реализует эту границу.

## 6. Call-site миграции, необходимые до узкой runtime-роли

Приоритетные пакеты дальнейшей работы:

1. **Reminder worker:** заменить прямые candidate/recheck/advance/cleanup функции на специализированные capability interfaces; отдельно решить durable lease/claim schema и multi-worker semantics. До отдельного schema approval lease не добавлять.
2. **Consent and subscription reads:** перевести `has_privacy_consent`, `get_subscription`, `get_subscription_for_cancellation`, `get_account_close_subscription_state` на purpose-bound read capabilities с согласованным fence/transaction поведением.
3. **Terms:** выделить узкую capability для принятия и проверки версии условий; не смешивать юридическое согласие с privacy consent.
4. **Payment reconciliation:** сгруппировать ручное восстановление, inbox review, orphan payment и chain cancellation в отдельные operator capabilities с явным actor/purpose и audit requirements. Не переносить их в общий пользовательский USER_DATA capability без анализа полномочий.
5. **AI reconciliation:** выделить admin-only capability для очереди и атомарного завершения reservation; проследить `_finish_ai_request()` и таблицу `ai_usage`.
6. **Operational queue:** отдельный read-only operator projection с фиксированным набором таблиц; не давать обычному пользователю доступ к admin queues.
7. **Expense cleanup:** перенести в ограниченную maintenance capability либо отдельную housekeeping роль; не давать обычному handler-процессу произвольное право DELETE только ради cleanup.

После каждого пакета необходимы call-site tests и проверка фактических SQL-операций. Для PostgreSQL — отдельные тесты на одну транзакцию/соединение, lock order, ownership, affected-row checks и fail-closed behavior.

## 7. Что нельзя считать доказанным

- Инвентаризация не доказывает, что все функции в `commercial_storage.py` вызываются. В отчёт включены только функции, для которых найден фактический runtime-вызов из проверенных модулей.
- Наличие импорта не считалось достаточным доказательством вызова.
- Неиспользуемые/совместимые функции не удалялись и не объявлялись dead code.
- Список таблиц не является готовым GRANT manifest: нужны точные операции SELECT/INSERT/UPDATE/DELETE по каждому пути и столбцу, включая динамические SQL участки.
- Не проверялись PostgreSQL каталоги, фактические grants, ownership, schema/search_path, Neon target, миграции, runtime или Telegram.
- Тесты не запускались; GitHub Actions не запускались.
- Никаких изменений БД, Neon, ролей, grants, SQL-схемы, runtime-конфигурации, merge, PR или deployment не выполнялось.

## 8. Результат и следующий этап

G384 подтверждает, что текущий прямой SQL слой — не только исторический остаток: он задействован в пользовательских, worker и operator путях. Следующий безопасный шаг — G385: сформировать точную таблицу **runtime call-site → функция → SQL verb → таблица → purpose/actor → целевой capability**, начиная с payment/reconciliation и reminder worker. Это даст основу для узкого GRANT manifest, но само по себе ещё не разрешит выбирать DB/schema/roles или подключаться к Neon.

