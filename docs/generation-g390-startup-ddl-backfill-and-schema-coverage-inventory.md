# G390 — точная инвентаризация startup DDL, индексов и backfill

Дата: 2026-12-28  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `783964f99c68860d3e30383ec29d66e9aaef0c76` (G389)  
Тип работы: read-only source audit; без изменения runtime-кода, SQL, схемы или БД.

## 1. Executive result

G390 детализирует G382/G386 по фактическому PostgreSQL startup path.

В обычном запуске `main.main()` перед созданием Telegram Bot вызываются:
- `storage.init_db()`;
- `commercial_storage.init_commercial_db()`.

В `commercial_storage.init_commercial_db()` найдены:
- 23 `CREATE TABLE IF NOT EXISTS`;
- 9 `CREATE INDEX IF NOT EXISTS` (включая 2 unique indexes);
- 7 introspection queries в `information_schema.columns`, все с жёстким `table_schema='public'`;
- 16 additive column changes (13 явных ALTER statements + 3 динамических ALTER для ai_usage);
- 3 data backfill операции.

В `storage.init_db()` дополнительно создаются `user_answers` и `diagnostic_progress`. PostgreSQL money migration имеет отдельный explicit guard и может выполнять DDL/data conversion только при legacy schema и `ALLOW_LEGACY_MONEY_MIGRATION=1`; но сам вызов migration check всё равно происходит при обычном старте.

**Следствие:** текущий bot runtime credential должен иметь DDL и backfill права, чтобы startup не падал. Это несовместимо с целевой least-privilege runtime моделью G378/G381. Нельзя решить это выдачей runtime роли CREATE/ALTER/UPDATE прав; требуется отдельный migration/bootstrap executor и read-only readiness.

## 2. PostgreSQL startup flow

### 2.1. Entry point

`main.py`:
1. проверяет `BOT_TOKEN`;
2. вызывает `init_db()`;
3. вызывает `init_commercial_db()`;
4. только после этого создаёт Telegram Bot и Dispatcher;
5. запускает polling и reminder worker.

Комментарии в коде говорят, что schema initialization должна завершиться до Telegram session. Однако это не read-only readiness: обе init функции содержат schema creation, compatibility migrations или data backfill.

### 2.2. Base storage

`storage.init_db()` для PostgreSQL:
- `CREATE TABLE IF NOT EXISTS user_answers`;
- `_migrate_postgres_money_schema(conn)`;
- `CREATE TABLE IF NOT EXISTS diagnostic_progress`;
- commit.

`_migrate_postgres_money_schema()`:
- читает `information_schema.columns` для `public.user_answers`;
- если текущие `*_kopecks` уже существуют и legacy ruble columns отсутствуют, проверяет BIGINT/NOT NULL и возвращается;
- если обнаружена legacy схема, без `ALLOW_LEGACY_MONEY_MIGRATION=1` завершает startup ошибкой;
- при explicit enable проверяет значения, затем переименовывает 5 money columns, снимает default, нормализует NULL в 0, меняет тип на BIGINT, ставит NOT NULL и DEFAULT 0.

Это отдельная legacy money migration, не часть G374/G376 ledger artifact. Её будущая миграционная история должна быть зафиксирована отдельно; обычный runtime startup не должен запускать её.

## 3. Все 23 коммерческие таблицы

`commercial_storage.init_commercial_db()` содержит следующие CREATE TABLE statements:

| № | Таблица | Домен / назначение |
|---:|---|---|
| 1 | `payment_intents` | intent для invoice/checkout |
| 2 | `payment_user_locks` | сериализация payment transitions по пользователю |
| 3 | `payments` | immutable payment/refund ledger |
| 4 | `telegram_subscription_chains` | recurring subscription chain |
| 5 | `subscription_cancel_confirmations` | ручные confirmation records для cancellation |
| 6 | `confirmed_payment_reviews` | durable payment review queue |
| 7 | `telegram_payment_events` | Telegram payment inbox |
| 8 | `payment_recovery_confirmations` | operator payment recovery confirmation |
| 9 | `subscriptions` | текущий entitlement и auto-renew state |
| 10 | `financial_snapshots` | результаты финансовой диагностики |
| 11 | `action_tasks` | задачи плана |
| 12 | `task_schedule_events` | история переноса сроков задач |
| 13 | `action_plan_revisions` | версии плана |
| 14 | `plan_diagnostic_links` | связь плана с диагностикой |
| 15 | `user_reminders` | настройки пользовательских напоминаний |
| 16 | `task_reminders` | task-level reminder schedule |
| 17 | `ai_consents` | отдельное согласие на AI |
| 18 | `privacy_acceptances` | версия privacy consent |
| 19 | `terms_acceptances` | версия условий сервиса |
| 20 | `ai_usage` | месячная квота и стоимость AI |
| 21 | `expense_breakdowns` | детализация расходов |
| 22 | `ai_request_reconciliation_confirmations` | operator AI reconciliation |
| 23 | `ai_requests` | reservation/settlement ledger AI запросов |

В SQL этих 23 CREATE TABLE statements не найдено ни одного `REFERENCES`, `FOREIGN KEY` или `CHECK` выражения. Это наблюдение о текущих startup SQL statements, а не утверждение, что на реальном target нет дополнительных constraints: target не инспектировался.

## 4. Все 9 коммерческих индексов

| Индекс | Таблица | Тип / назначение |
|---|---|---|
| `idx_subscription_chains_user_state` | `telegram_subscription_chains` | user/state lookup |
| `idx_subscription_chains_user_payload` | `telegram_subscription_chains` | user/invoice payload lookup |
| `idx_subscription_chains_last_charge` | `telegram_subscription_chains` | last charge lookup |
| `idx_telegram_payment_events_status_received` | `telegram_payment_events` | inbox status/time |
| `idx_task_schedule_events_user_task` | `task_schedule_events` | user/task history |
| `idx_action_plan_revisions_previous` | `action_plan_revisions` | UNIQUE previous plan link |
| `idx_plan_diagnostic_links_user` | `plan_diagnostic_links` | user diagnostic history |
| `idx_task_reminders_due` | `task_reminders` | due reminder selection |
| `idx_action_tasks_supersedes` | `action_tasks` | UNIQUE partial index for non-null supersedes_task_id |

Наличие `IF NOT EXISTS` не превращает создание индекса в read-only операцию. Обычный runtime всё равно требует schema CREATE privileges.

## 5. Additive migrations: 16 column changes

### 5.1. Явные ALTER TABLE statements (13)

| Таблица | Добавляемая колонка | Тип / default |
|---|---|---|
| `action_tasks` | `schedule_locked` | INTEGER NOT NULL DEFAULT 0 |
| `action_tasks` | `plan_id` | TEXT NOT NULL DEFAULT '' |
| `action_tasks` | `supersedes_task_id` | TEXT |
| `user_reminders` | `interval_hours` | INTEGER NOT NULL DEFAULT 24 |
| `user_reminders` | `timezone_name` | TEXT NOT NULL DEFAULT 'UTC' |
| `user_reminders` | `daily_time` | TEXT NOT NULL DEFAULT '09:00' |
| `payment_recovery_confirmations` | `user_id` | BIGINT |
| `payment_recovery_confirmations` | `auto_renew` | INTEGER |
| `payment_intents` | `checkout_claimed_at` | TEXT |
| `payment_intents` | `checkout_query_id` | TEXT |
| `subscriptions` | `auto_renew` | INTEGER NOT NULL DEFAULT 1 |
| `subscriptions` | `last_payment_charge_id` | TEXT NOT NULL DEFAULT '' |
| `payments` | `status` | TEXT NOT NULL DEFAULT 'paid' |

### 5.2. Динамические ALTER для ai_usage (3)

Цикл добавляет, если отсутствует:
- `input_tokens BIGINT NOT NULL DEFAULT 0`;
- `output_tokens BIGINT NOT NULL DEFAULT 0`;
- `cost_kopecks BIGINT NOT NULL DEFAULT 0`.

Итого: 16 additive column changes.

### 5.3. Schema introspection namespace

PostgreSQL ветка проверяет наличие колонок в семи таблицах через `information_schema.columns`:
- `subscriptions`;
- `payment_intents`;
- `payments`;
- `ai_usage`;
- `payment_recovery_confirmations`;
- `user_reminders`;
- `action_tasks`.

Все запросы используют `table_schema='public'`. `storage._migrate_postgres_money_schema()` также жёстко использует `public.user_answers`.

Пока exact schema не выбрана, эти запросы не соответствуют G378 namespace design. Нельзя просто заменить строку `public` на пользовательское имя без отдельного миграционного/identifier-safety контракта.

## 6. Data backfill: 3 операции

### B1. Создание task reminders для уже открытых задач

`INSERT INTO task_reminders ... SELECT ... FROM action_tasks WHERE status='open' ON CONFLICT(task_id) DO NOTHING`.

- создаёт task reminder для каждой существующей открытой задачи;
- `next_at` берётся из `action_tasks.due_at`;
- `enabled=1`, `last_sent_at=NULL`;
- конфликт по task_id игнорируется.

Это data write при каждом startup. Даже если при повторном запуске обычно ничего не вставляется, runtime credential всё равно требует INSERT.

### B2. Legacy plan_id для action_tasks

`UPDATE action_tasks SET plan_id='legacy-' || CAST(user_id AS TEXT) || '-' || created_at WHERE plan_id=''`.

- backfill группирует старые задачи по user_id + created_at;
- выполняется при каждом старте;
- требует UPDATE на `action_tasks`.

### B3. last_payment_charge_id для активных подписок

`UPDATE subscriptions SET last_payment_charge_id = COALESCE((SELECT charge_id FROM payments WHERE payments.user_id=subscriptions.user_id AND payments.status='paid' ORDER BY created_at DESC LIMIT 1),'') WHERE last_payment_charge_id='' AND status='active'`.

- выбирает последний paid charge для активной подписки;
- не заменяет `telegram_charge_id`, который сохраняет исходный charge для cancellation;
- требует SELECT на `payments` и UPDATE на `subscriptions`.

Эти backfills должны стать версионированными, идемпотентными migration steps с отдельными precondition/postcondition checks. Не оставлять их в обычном bot startup.

## 7. Что означает эта поверхность для ролей

Текущий startup process одновременно требует:
- CREATE TABLE / CREATE INDEX;
- ALTER TABLE;
- SELECT из information_schema;
- INSERT в task_reminders;
- UPDATE action_tasks;
- SELECT payments;
- UPDATE subscriptions;
- потенциально ALTER/UPDATE user_answers при explicit legacy migration.

Нельзя обеспечить least-privilege runtime роль и сохранить такой startup path без изменения архитектуры. Выдача обычному боту schema owner или широких DDL прав противоречит G378/G381.

Правильное разделение:
1. migration/bootstrap executor: ограниченные DDL и backfill privileges, только для вручную запускаемого процесса;
2. read-only readiness: target identity, migration ledger, fingerprint, role/security status;
3. bot runtime: только заранее утверждённые операции application capabilities;
4. operator/worker paths: отдельные ограниченные полномочия по G385/G389, если они остаются отдельными процессами.

Capability abstraction в Python не является PostgreSQL security boundary, если все процессы используют один login/connection string.

## 8. Migration ledger coverage gap

G374/G376 source artifacts pin:
- Authorization Fence table migration candidate;
- schema migration ledger table.

Они не pin-ят и не покрывают:
- 23 commercial tables;
- 9 indexes;
- 16 additive column changes;
- 3 backfills;
- 2 base tables from `storage.init_db()`;
- legacy money migration;
- current public-schema assumptions.

Следовательно, G376 ledger DDL сам по себе не даёт безопасного способа перевести текущую application schema. Перед runner implementation нужна полная immutable migration inventory: каждый artifact key, predecessor/result version, raw-byte SHA-256, expected schema objects, backfill preconditions, transaction semantics and recovery strategy.

Не создавать один гигантский migration artifact, копирующий весь startup function. Разбить по логическим доменам/зависимостям и проверить каждый артефакт отдельно.

## 9. Рекомендуемый следующий порядок

1. Составить полную versioned migration inventory для 23 таблиц, 9 индексов, 16 column additions и 3 backfills.
2. Отдельно решить и записать exact schema namespace; все introspection/readiness queries должны использовать безопасное schema resolution.
3. Для каждого backfill определить row count bounds, idempotency, pre/postcondition, rollback/recovery, owner evidence.
4. Определить отдельный migration executor и отсутствие DDL полномочий у bot runtime.
5. Только после WP-0 exact disposable PG17 target approval и отдельной approval на runner — реализовывать и тестировать миграции.
6. Перевести `main.py` на read-only readiness; normal startup не вызывает mutating init functions.
7. Проверить least-privilege role с реальными runtime callsites и отдельными worker/operator processes.

## 10. Verification / non-actions

- Источники: `main.py`, `storage.py`, `commercial_storage.py` на HEAD G389.
- Счётчики CREATE/INDEX/ALTER/backfill получены статическим разбором startup SQL statements.
- Не проверялась реальная схема Neon/PostgreSQL.
- Не проверялись права, ownership, schema/search_path или фактическое наличие таблиц.
- SQL/DDL не исполнялся; миграции не создавались.
- Тесты и GitHub Actions не запускались.
- Code, tests, DB, Neon, runtime config, deployment, merge и PR не менялись.

## 11. Verdict

Обычный startup в текущем виде несовместим с PostgreSQL least-privilege runtime. G390 фиксирует полный scope миграционной работы, которую нужно вынести из `init_db()` / `init_commercial_db()` до безопасного PostgreSQL production switch. PostgreSQL runtime остаётся NOT READY / FAIL CLOSED.
