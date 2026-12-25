# G83 — Функциональная карта внутренних SQL-точек входа и привязка к bounded contexts

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Основа: статическое чтение `storage.py` и `commercial_storage.py`; без запуска кода и подключения к БД.

## 1. Проверенные исходники

| Файл | Blob SHA | Строк |
|---|---|---:|
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | 535 |
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` | 4073 |

Это те же исходные SHA, что были зафиксированы в G82. Анализ охватывает функции, объявленные непосредственно в этих двух модулях. SQL, формируемый внутри вспомогательных функций, также отмечен. Это статическая карта, не AST/dataflow proof и не runtime evidence.

## 2. Главный вывод

Внутренние SQL-вызовы сосредоточены в двух модулях-хранилищах. Разделение на bounded contexts пока отсутствует на физическом уровне: единый `commercial_storage.py` содержит платежи, продуктовые данные, напоминания, AI, согласия и удаление аккаунта; `init_commercial_db()` создаёт схемы нескольких контекстов одним стартовым проходом.

Нельзя просто перенести функции «по файлам»: часть операций сейчас выполняется в общей транзакции или использует общие блокировки. Перед разделением необходимы отдельные миграционные контракты, явные UoW/репозитории, единая lifecycle fence и проверенная межконтекстная последовательность.

## 3. Карта `storage.py`

| Функция / строки | SQL-класс | Объекты | Целевой контекст | Решение |
|---|---|---|---|---|
| `_backend` 34–41 | конфигурация | — | S0 | Оставить конфигурационным адаптером; не выполнять побочные эффекты |
| `_execute` 95–101 | SQL helper | все SQL | S0 | Заменить универсальный helper адаптерными dialect/connection ports; не считать репозиторием |
| `get_db` 103–135 | соединение | все таблицы | S0 | Извлечь фабрики соединений; не читать env/не выбирать production DB внутри domain repository |
| `_sqlite_create_user_table` 137–153 | DDL | `user_answers` | S0/P1 | Перенести DDL в версионированную миграцию P1 |
| `_migrate_sqlite_money_schema` 155–261 | introspection + DDL + DML + transaction | `user_answers`, временная `user_answers_v2` | S0/P1 | Вывести из старта; отдельная явно разрешаемая legacy migration, quarantine и receipt |
| `_migrate_postgres_money_schema` 263–330 | introspection + ALTER/UPDATE | `user_answers` | S0/P1 | Версионированная PG migration; доказать parity с SQLite |
| `init_db` 332–373 | DDL + migration dispatch + commit | `user_answers`, `diagnostic_progress` | S0/P1 | Runtime startup заменить read-only readiness; schema changes только migration runner |
| `get_user` 375–396 | SELECT | `user_answers` | P1 | Product repository; все predicates должны быть generation-scoped |
| `_save_user_record` 398–431 | UPSERT | `user_answers` | P1 | Внутренний метод ProductUnitOfWork; запрет user_id-only ownership |
| `save_user` 433–437 | UPSERT + commit | `user_answers` | P1 | Перенести в UoW; передавать неизменный UserDataContext |
| `complete_diagnostic` 439–449 | UPSERT + DELETE + commit | `user_answers`, `diagnostic_progress` | P1 | Единая операция финализации с operation receipt/idempotency |
| `save_progress` 451–475 | UPSERT + commit | `diagnostic_progress` | P1 | Context-bound progress repository; проверять generation на каждом write |
| `get_progress` 477–509 | SELECT | `diagnostic_progress` | P1 | Context-bound read |
| `delete_progress` 511–519 | DELETE + commit | `diagnostic_progress` | P1/OPS1 | Удалять только в lifecycle-coordinated product cleanup либо в scoped flow |
| `delete_user` 521–535 | DELETE + commit | `user_answers`, `diagnostic_progress` | P1/OPS1 | Legacy helper; убрать после caller migration. Не заменяет полное удаление аккаунта |

### Особые риски storage.py

1. `init_db()` одновременно создаёт таблицы, выбирает backend, выполняет legacy migration и делает commit. Это несовместимо с правилом «startup = read-only readiness».
2. SQLite legacy migration делает `BEGIN IMMEDIATE`, копирует строки во временную таблицу, затем `DROP TABLE` + `ALTER TABLE`; она должна быть отдельной миграцией с preflight/quarantine/receipt и rehearsal.
3. PostgreSQL legacy migration содержит последовательные `ALTER TABLE` и `UPDATE`; ей нужен явный transaction/rollback контракт и версия миграции.
4. `_execute` меняет placeholder простым `replace("?", "%s")`; это инфраструктурная деталь и не должна становиться частью доменных репозиториев.
5. Все продуктовые CRUD здесь используют только `user_id`; generation isolation пока не реализована.

## 4. Карта `commercial_storage.py` по доменам

### 4.1 Schema / startup — S0 и отдельные миграции контекстов

| Функция / строки | SQL-класс | Объекты / охват | Целевой контракт |
|---|---|---|---|
| `init_commercial_db` 32–344 | DDL, indexes, backfill DML, introspection, commit | таблицы PAYMENT, PRODUCT, CONSENT, AI и MIXED | Разделить на C1/P1/P2/PAY1/AI1/OPS1 migration units; startup только readiness. Не переносить единый initializer целиком |

Initializer включает создание нескольких независимых доменов и data-changing операции. Миграционный runner не должен автоматически выводить ownership по имени таблицы. Для каждой таблицы требуется утверждённая классификация и migration receipt. Backfill, который выводит связь по user_id/created_at или выбирает «последнюю» оплату по timestamp, требует отдельного доказательства и quarantine для неоднозначных строк.

### 4.2 PAYMENT — PAY1

| Функции | SQL-профиль / таблицы |
|---|---|
| `create_payment_intent`, `mark_payment_intent_failed`, `get_payment_intent`, `claim_payment_intent_for_checkout` | INSERT/SELECT/UPDATE `payment_intents`; блокировка `payment_user_locks`; проверка `subscriptions` |
| `activate_subscription`, `record_confirmed_payment_for_review`, `list_confirmed_payment_reviews` | транзакционные чтения/записи `payments`, `payment_intents`, `subscriptions`, `telegram_subscription_chains`, `confirmed_payment_reviews`, payment events |
| `_payment_recovery_candidate`, `_first_payment_recovery_mode`, `prepare_payment_recovery_confirmation`, `claim_payment_recovery_confirmation`, `list_payment_recovery_confirmations`, `release_payment_recovery_confirmation`, `recover_confirmed_first_payment` | recovery confirmation, payments, subscription/chain evidence; exact locks and CAS |
| `record_telegram_payment_event`, `get_telegram_payment_event`, `get_telegram_payment_event_status`, `mark_telegram_payment_event_review`, `mark_telegram_payment_event_processed`, `list_pending_telegram_payment_events` | durable Telegram payment inbox and review states |
| `list_telegram_subscription_chains`, `get_telegram_subscription_chain`, `prepare_chain_cancel_confirmation`, `claim_chain_cancel_confirmation`, `list_chain_cancel_confirmations`, `finish_chain_cancel_confirmation`, `mark_telegram_subscription_chain_cancelled` | chain ledger and cancellation confirmations |
| `get_subscription`, `get_subscription_for_cancellation`, `mark_subscription_cancelled`, `sync_subscription_auto_renew` | subscription and chain exact-match updates |
| `get_payment_by_charge_id`, `mark_payment_refund_pending`, `mark_payment_refunded`, `_renewal_recovery_state`, `prepare_payment_renewal_recovery_confirmation`, `recover_confirmed_renewal_payment`, `has_unresolved_payment_activity`, `record_orphan_star_payment_for_refund`, `reconcile_payment_event_as_processed` | refund/recovery/reconciliation, payments/events/reviews/subscription chain |

**PAY1 boundary:** payment records, Telegram charge IDs, payment inbox, subscription chain, refunds, payment locks and payment reconciliation remain payment-owned. They must not acquire generation_id by default. Payment cancellation/refund remains separate from deletion of product data. Product entitlement checks may read a payment-owned projection, but payment ledger writes must not be hidden inside product cleanup.

### 4.3 PRODUCT — P1

| Функции | SQL-профиль / таблицы |
|---|---|
| `finalize_diagnostic`, `record_financial_snapshot`, `get_financial_snapshots` | progress/profile validation, snapshots insert/retention; diagnostic finalization transaction |
| `add_plan_tasks`, `list_tasks`, `complete_task`, `_rebalance_overdue_tasks_in_transaction`, `rebalance_overdue_tasks`, `reschedule_task` | `action_tasks`, `task_reminders`, `action_plan_revisions`, `task_schedule_events` |
| `get_repeatedly_rescheduled_tasks`, `get_task_schedule_history`, `get_plan_adherence`, `task_progress`, `get_plan_calendar`, `get_plan_history`, `get_archived_open_tasks`, `carry_forward_archived_task` | reads and writes across plan/task history and schedule |
| `save_expense_breakdown`, `get_expense_breakdown`, `cleanup_expired_expense_breakdowns`, `delete_expense_breakdown` | `expense_breakdowns`; TTL cleanup is product data mutation |

**P1 boundary:** every query/write, including subqueries, joins, UPSERT conflict targets and cleanup, must carry the immutable UserDataContext and generation ownership. Diagnostic finalization needs a durable idempotency receipt; current transaction alone does not provide crash-safe replay identity. FSM-only expense/debt/savings drafts are not represented by these persistent tables and need separate lifecycle handling.

### 4.4 P2 — reminder settings, scheduling and delivery queue

| Функции | SQL-профиль / таблицы |
|---|---|
| `_plan_task_due_days`, `_next_daily_reminder_at` | pure helpers, no SQL |
| `get_reminder_settings`, `get_reminder_interval_hours`, `_upsert_reminder_settings`, `set_reminder_interval_hours`, `set_reminder_timezone`, `set_reminder_daily_time`, `set_reminders` | `user_reminders` settings |
| `get_due_reminders`, `is_reminder_due`, `advance_reminder` | `user_reminders` due queue and advancement |
| `get_due_task_reminders`, `is_task_reminder_due`, `advance_task_reminder` | `task_reminders` joined to `action_tasks` and `user_reminders` |

**P2 boundary:** reminder settings are product-owned; queue occurrence/lease/delivery authorization is generation-bound. A due query returning only user_id is insufficient. Carry generation_id and immutable context through queue claim, lease, final consent/subscription check and Telegram delivery; record delivery/unknown outcome. Settings migration and delivery-worker migration are separate steps.

### 4.5 AI1 — AI consent, quota, provider usage and request lifecycle

| Функции | SQL-профиль / таблицы |
|---|---|
| `set_ai_consent`, `has_ai_consent`, `revoke_ai_consent` | `ai_consents` mutable user_id projection |
| `can_spend_ai_budget`, `record_ai_cost`, `consume_ai_quota` | `ai_usage` user quota plus period spend aggregation |
| `begin_ai_request`, `reserve_ai_request`, `_finish_ai_request`, `settle_ai_request_by_id`, `fail_ai_request_by_id`, `settle_ai_request` | `ai_requests`, `ai_usage`; request reservation/settlement |
| `get_operational_queue_summary`, `list_pending_ai_requests`, `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation`, `reconcile_ai_request` | reconciliation and operational queues |

**AI1 boundary:** separate generation-scoped user quota from non-deletable global provider accounting. `ai_usage` currently serves more than one accounting purpose; deletion of a user's rows can erase contribution to global budget aggregation. AI consent and request reservation need the same durable per-user lifecycle fence as privacy revoke/account deletion. Provider call stays outside DB transaction, but must be correlated by stable operation_id; final generation+primary consent+AI consent+entitlement fence is required immediately before Telegram delivery. UNKNOWN provider outcomes cannot be released by TTL or blind retry.

### 4.6 C1 / OPS1 — consent evidence and lifecycle cleanup

| Функции | SQL-профиль / таблицы |
|---|---|
| `accept_terms`, `has_accepted_terms` | `terms_acceptances`; terms evidence, distinct from privacy consent |
| `accept_privacy_consent`, `has_privacy_consent` | `privacy_acceptances`; mutable current projection, not append-only grant/revoke history |
| `revoke_privacy_consent` | cross-domain deletes of AI reconciliation, product/AI/consent records |
| `delete_account_data` | cross-domain deletes of product/AI/consent records plus subscription status update; payment ledger intentionally retained |

**C1/OPS1 boundary:** consent evidence/version history and generation lifecycle must be separated. Revoke/delete are not ordinary storage helpers: they require durable operation journal, generation mutex, deletion ledger/tombstone receipt, ordered bounded cleanup and replay after restore. Subscription cancellation remains a payment operation and must be orchestrated without deleting payment evidence. The current cross-domain loops over table names do not prove all writers are fenced.

## 5. Cross-cutting SQL and transaction primitives

| Primitive | Current location | Required target |
|---|---|---|
| `get_db`, `_backend`, `_execute` | storage.py | S0 connection/dialect adapters, injected dependencies |
| `BEGIN IMMEDIATE` | SQLite branches in AI and migration paths | SQLite lifecycle/AI/payment UoW semantics documented and tested |
| PostgreSQL `FOR UPDATE` / advisory lock | payment and AI transaction paths | explicit repository lock protocol; avoid hash-based user lock collision assumptions without review |
| `payment_user_locks` | PAY1 | payment-only lock domain; not a substitute for generation lifecycle mutex |
| `conn.commit/rollback` inside many public helpers | both modules | transaction ownership moves to UoW/coordinator; avoid nested/partial commits |
| dynamic table loop in revoke/delete | commercial_storage.py | explicit typed cleanup steps, versioned registry, rowcount/postconditions |
| schema introspection | initializers and legacy migrations | migration preflight/readiness only; never implicit runtime DDL |

## 6. Dependency and implementation order

1. **S0:** freeze current schema baseline; extract connection factory and read-only readiness contract. Runtime imports/startup must not mutate schema.
2. **C1 + OPS1-F:** consent evidence model, generation row/mutex, immutable context capture, lifecycle operation journal, deletion ledger/tombstone receipt.
3. **P1:** SQLite and PostgreSQL product adapters; migrate all profile/progress/diagnostic/plan/task/expense callers to context-bound repositories; diagnostic operation receipt.
4. **PAY1:** separate payment migrations/adapters and preserve payment lifecycle independently. It can proceed after S0 in parallel with OPS1-F, but no payment code is to be changed under this audit.
5. **P2:** reminder settings/queue/delivery adapters after C1 + OPS1-F + P1; delivery fence and durable receipt.
6. **AI1:** after C1 + OPS1-F and G42/G44 accounting/coordinator decisions; migrate consent, quota, provider accounting, request lifecycle and delivery fence.
7. **OPS1-C:** complete close saga, bounded cleanup, startup/restore replay, operator review, final postconditions after concrete context adapters exist.

No stage is authorized merely by this sequence. Owner approvals and current project restrictions remain in force.

## 7. Static coverage limitations

- The report maps declared functions and SQL-like statements found in their bodies; dynamically composed SQL and SQL hidden in imported helpers may require AST/dataflow review.
- Function names/line numbers are tied to the two blob SHAs in section 1 and must be regenerated if either source changes.
- No database catalog, SQLite file, Neon branch, production service, Telegram API or provider was accessed.
- No DDL/DML, tests, Python compile, GitHub Actions, deployment, restart, merge, PR retargeting or PR state change was performed.
- No runtime correctness, concurrency, migration parity, deletion completeness or release readiness is claimed.

## 8. Release status

**NO-GO remains.** This work is a static inventory, not implementation or verification. G34 and D-01–D-10 remain open; concrete adapters, lifecycle fences, migration receipts, accounting separation, full test execution, isolated DB parity and release evidence are still required. Existing production and test restrictions remain unchanged.
