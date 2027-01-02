# G83 — function-to-table map of internal SQL entrypoints

Дата: 23.12.2026  
Базовый commit: `45600b52104ac3c98c5b31f0d63d092139820217`  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: статический разбор исходников; SQL не исполнялся.

## 1. Объём и метод

Проверены `storage.py` (blob `c09a051b452123071991cea517d53b124185d91b`) и `commercial_storage.py` (blob `b0a823cebfc5ed294a3828258175a1f857768c2e`) на базовом commit выше. Сопоставлены connection/SQL helpers, schema initializers, прямые SQL-фрагменты, доменные функции, cleanup/revoke/delete и cross-domain reads.

Классы операций:
- **DDL** — CREATE/ALTER/DROP/RENAME и создание индексов.
- **DML** — INSERT/UPDATE/DELETE/UPSERT и backfill.
- **READ** — SELECT по данным продукта.
- **INTROSPECTION** — чтение каталога схемы/колонок/индексов.
- **TX/CONNECTION** — соединение, placeholder adaptation, транзакционные границы и блокировки.

Это function-to-table map для двух storage-модулей, а не утверждение о полном runtime callgraph. Динамические SQL fragments и внешние entrypoints требуют отдельной AST/runtime проверки после снятия ограничений.

## 2. Core storage — `storage.py`

| Функция | Таблицы / объекты | SQL-класс | Целевой контракт |
|---|---|---|---|
| `_backend`, `_migration_allowed` | env/config, без таблиц | CONFIG | S0: backend selection и migration authorization вынести из доменных репозиториев |
| `_execute` | все SQL вызывающие модули | TX/CONNECTION | S0: единый параметризованный SQL execution port; не доменный repository |
| `get_db` | SQLite file / PostgreSQL connection | TX/CONNECTION | S0: injected connection factory; runtime не должен выбирать произвольную БД по неявному env |
| `_validate_progress_payload` | JSON payload для `diagnostic_progress` | VALIDATION | P1: pure validation; без SQL |
| `_sqlite_create_user_table` | `user_answers` / staging table `user_answers_v2` | DDL | S0/P1: только versioned migration |
| `_migrate_sqlite_money_schema` | `user_answers`, `user_answers_v2`, `sqlite_master`, `PRAGMA table_info/index_list` | INTROSPECTION + READ + DML + DDL + TX | S0/P1: отдельная явно разрешённая migration; rebuild включает DROP/RENAME |
| `_migrate_postgres_money_schema` | `information_schema.columns`, `user_answers` | INTROSPECTION + READ + DML + DDL | S0/P1: versioned PostgreSQL migration; не runtime readiness |
| `init_db` | `user_answers`, `diagnostic_progress` | DDL + INTROSPECTION + migration dispatch + TX | S0/P1: разделить schema apply и read-only readiness |
| `get_user` | `user_answers` | READ | P1: UserDataContext-bound profile repository |
| `_save_user_record` | `user_answers` | DML UPSERT | P1: внутренний метод ProductUnitOfWork, только с immutable owner context |
| `save_user` | `user_answers` | DML + TX | P1: profile repository |
| `complete_diagnostic` | `user_answers`, `diagnostic_progress` | DML + TX | P1: атомарный diagnostic finalization command/receipt |
| `save_progress` | `diagnostic_progress` | DML UPSERT + TX | P1: progress repository с generation fence |
| `get_progress` | `diagnostic_progress` | READ + pure JSON validation | P1: progress repository |
| `delete_progress` | `diagnostic_progress` | DML + TX | P1: progress repository; очистка должна быть частью lifecycle close при revoke/delete |

**S0 вывод:** `get_db` и `_execute` — инфраструктурные точки, не ownership boundary. Ни одна из них не передаёт `UserDataContext`; generation ownership должен обеспечиваться repository/UoW и SQL predicates, а не connection factory.

## 3. Commercial schema initializer — `init_commercial_db`

### Таблицы, создаваемые initializer

| Контекст | Таблицы |
|---|---|
| PAYMENT | `payment_intents`, `payment_user_locks`, `payments`, `telegram_subscription_chains`, `subscription_cancel_confirmations`, `confirmed_payment_reviews`, `telegram_payment_events`, `payment_recovery_confirmations`, `subscriptions` |
| P1 — PRODUCT | `financial_snapshots`, `action_tasks`, `task_schedule_events`, `action_plan_revisions`, `plan_diagnostic_links`, `task_reminders` |
| P2 — PRODUCT / reminders | `user_reminders`, `expense_breakdowns` |
| C1 — CONSENT_EVIDENCE | `ai_consents`, `privacy_acceptances`, `terms_acceptances` |
| AI1 | `ai_usage`, `ai_request_reconciliation_confirmations`, `ai_requests` |

### Операции внутри initializer

- **DDL:** набор `CREATE TABLE IF NOT EXISTS` для перечисленных таблиц и `CREATE INDEX IF NOT EXISTS` для subscription chains, Telegram payment inbox, task schedule, plan links, task reminders и superseded tasks.
- **INTROSPECTION:** PostgreSQL — `information_schema.columns`; SQLite — `PRAGMA table_info` для subscriptions, payment_intents, payments, ai_usage, payment_recovery_confirmations, user_reminders и action_tasks.
- **DDL ALTER:** добавление новых колонок в action_tasks, user_reminders, payment_recovery_confirmations, payment_intents, subscriptions, payments и ai_usage.
- **DML BACKFILL:** `INSERT … SELECT` для `task_reminders` из открытых `action_tasks`; backfill `action_tasks.plan_id`; backfill `subscriptions.last_payment_charge_id` по последнему paid payment.
- **TX:** один общий commit в конце initializer.

**Маршрутизация:** initializer нельзя сохранять как единую миграцию. Разделить на S0 (migration runner/receipts), C1, P1, P2, PAY1, AI1 и OPS1 согласно G77. Backfill reminders относится к P2; plan_id — P1; subscription/payment backfills — PAY1; AI usage columns — AI1. Runtime startup должен только проверять ожидаемые версии/объекты и не выполнять DDL/DML.

## 4. PAYMENT — функции и таблицы

| Функции / группа | Таблицы | SQL-класс | Целевой контракт |
|---|---|---|---|
| `create_payment_intent`, `mark_payment_intent_failed`, `get_payment_intent`, `claim_payment_intent_for_checkout` | `payment_intents`, `payment_user_locks`, `subscriptions` | READ + DML + TX/row lock | PAY1: checkout intent repository; блокировка по user/payment scope |
| успешная запись платежа / renewal activation | `payments`, `payment_intents`, `subscriptions`, `telegram_subscription_chains`, `payment_user_locks` | READ + DML + TX | PAY1: payment coordinator; проверка exact charge/payload/amount/currency |
| `record_confirmed_payment_for_review`, `list_confirmed_payment_reviews`, `_payment_recovery_candidate`, `_first_payment_recovery_mode` | `confirmed_payment_reviews`, `telegram_payment_events`, `payments`, `payment_intents`, `telegram_subscription_chains` | READ + DML + TX | PAY1: durable inbox/review; review не даёт entitlement |
| first/renewal recovery preparation and confirmation | `payment_recovery_confirmations`, `confirmed_payment_reviews`, `telegram_payment_events`, `payments`, `payment_intents`, `subscriptions`, `telegram_subscription_chains`, `payment_user_locks` | READ + DML + row locks + TX | PAY1: two-step operator recovery; exact evidence and reconciliation |
| `record_telegram_payment_event`, `get_telegram_payment_event`, `get_telegram_payment_event_status`, `mark_telegram_payment_event_review`, `mark_telegram_payment_event_processed`, `list_pending_telegram_payment_events` | `telegram_payment_events` | READ + DML | PAY1: durable payment inbox |
| `list_telegram_subscription_chains`, `get_telegram_subscription_chain` | `telegram_subscription_chains` | READ | PAY1: chain audit read model |
| chain cancellation prepare/claim/list/finish and mark-cancelled operations | `subscription_cancel_confirmations`, `subscriptions`, `telegram_subscription_chains`, `payment_user_locks` | READ + DML + row locks + TX | PAY1: exact-chain cancellation saga |
| `get_subscription`, `get_subscription_for_cancellation` | `subscriptions` | READ | PAY1: entitlement projection; cancellation lookup is distinct from active-access lookup |
| `mark_subscription_cancelled`, `sync_subscription_auto_renew` | `subscriptions`, `payments`, `telegram_subscription_chains`, `payment_user_locks` | READ + DML + row locks + TX | PAY1: exact original charge and chain consistency |
| `get_payment_by_charge_id`, `has_unresolved_payment_activity` | `payments`, `subscriptions`, `telegram_payment_events`, `confirmed_payment_reviews` | READ | PAY1: payment audit/guard |
| `mark_payment_refund_pending`, `mark_payment_refunded` | `payments`, `subscriptions`, `confirmed_payment_reviews`, `telegram_payment_events`, `telegram_subscription_chains`, `payment_user_locks` | READ + DML + row locks + TX | PAY1: refund state machine; preserve newer entitlement |
| `record_orphan_star_payment_for_refund` | `payments`, `payment_user_locks` | READ + DML + TX | PAY1: refund-only orphan ledger; never entitlement |
| `reconcile_payment_event_as_processed` | payment inbox + payment/entitlement/chain tables | READ + DML + row locks + TX | PAY1: exact inbox reconciliation |

PAYMENT scope is intentionally separate from generation IDs. The payment ledger and subscription history are retained through product privacy revoke/account deletion according to current policy. Do not cascade PAYMENT tables into PRODUCT generation deletion by convenience.

## 5. P1 — profile, diagnostic snapshots and action plans

| Функции | Таблицы | SQL-класс |
|---|---|---|
| `finalize_diagnostic` | `diagnostic_progress`, `user_answers`, `financial_snapshots`, `action_tasks`, `task_reminders`, `action_plan_revisions`, `plan_diagnostic_links` | READ + DML + TX; idempotency checks |
| `record_financial_snapshot`, `get_financial_snapshots` | `financial_snapshots` | DML + READ |
| `add_plan_tasks`, `list_tasks`, `complete_task` | `action_tasks`, `task_reminders`, `action_plan_revisions` | READ + DML + TX |
| `_rebalance_overdue_tasks_in_transaction`, `rebalance_overdue_tasks` | `action_tasks`, `task_reminders`, `task_schedule_events` | READ + conditional DML + TX |
| `reschedule_task` | `action_tasks`, `task_schedule_events`, `task_reminders` | READ + optimistic conditional DML + TX |
| `get_repeatedly_rescheduled_tasks`, `get_task_schedule_history` | `action_tasks`, `task_schedule_events` | READ |
| `get_plan_adherence`, `task_progress`, `get_plan_calendar` | `action_tasks` | READ |
| `get_plan_history` | `action_tasks`, `action_plan_revisions`, `plan_diagnostic_links` | READ + joins/aggregates |
| `get_archived_open_tasks`, `carry_forward_archived_task` | `action_tasks`, `task_reminders` | READ + DML + TX |

P1 needs one immutable context captured after primary consent. Every SELECT/UPDATE/DELETE/UPSERT must include generation ownership; plan/task/snapshot joins must bind both owner and generation. The current schema is keyed mainly by `user_id`, so a simple function signature change is insufficient.

## 6. P2 — expenses and reminders

| Функции | Таблицы | SQL-класс | Целевой контракт |
|---|---|---|---|
| `save_expense_breakdown`, `get_expense_breakdown`, `cleanup_expired_expense_breakdowns`, `delete_expense_breakdown` | `expense_breakdowns` | READ + DML + expiry cleanup | P2: expense repository; context-bound owner key |
| `get_reminder_settings`, `get_reminder_interval_hours`, `_upsert_reminder_settings`, `set_reminder_interval_hours`, `set_reminder_timezone`, `set_reminder_daily_time`, `set_reminders` | `user_reminders` | READ + DML + UPSERT + TX | P2: reminder settings repository |
| `get_due_reminders`, `is_reminder_due`, `advance_reminder` | `user_reminders` | READ + DML | P2/OPS1: due queue must carry generation/context and recheck before send |
| `get_due_task_reminders`, `is_task_reminder_due`, `advance_task_reminder` | `task_reminders`, `action_tasks`, `user_reminders` | READ + DML + joins | P2/OPS1: task queue + final delivery fence |

Reminder queue currently returns `user_id` or `(task_id,user_id,...)`; it does not carry immutable generation context or a durable delivery lease. This remains an implementation blocker from G14/G18/G66, not solved by this inventory.

## 7. C1 — consent and legal acceptance projections

| Функции | Таблицы | SQL-класс |
|---|---|---|
| `set_ai_consent`, `has_ai_consent`, `revoke_ai_consent` | `ai_consents` | UPSERT + READ + DELETE |
| `accept_privacy_consent`, `has_privacy_consent` | `privacy_acceptances` | UPSERT + READ |
| `accept_terms`, `has_accepted_terms` | `terms_acceptances` | UPSERT + READ |

These are mutable user_id-keyed projections, not append-only consent evidence. C1 must introduce versioned immutable grant/revoke evidence and serialize changes through the shared lifecycle fence. Existing functions cannot be treated as sufficient consent-generation history.

## 8. AI1 — quota, provider accounting projection and request reconciliation

| Функции | Таблицы | SQL-класс |
|---|---|---|
| `can_spend_ai_budget`, `record_ai_cost`, `begin_ai_request`, `_finish_ai_request`, `settle_ai_request_by_id`, `fail_ai_request_by_id` | `ai_usage`, `ai_requests` | READ + DML + reservation/settlement TX |
| `list_pending_ai_requests`, `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation`, `reconcile_ai_request` | `ai_requests`, `ai_request_reconciliation_confirmations`, `ai_usage` | READ + DML + row locks + TX |
| legacy quota/accounting functions `reserve_ai_request`, `settle_ai_request`, `consume_ai_quota` | `ai_usage` | READ + DML + TX |
| `get_operational_queue_summary` | payment queues + `ai_requests` + subscription chains | READ across PAY1/AI1 operational state |

AI1 must split per-user generation quota from global provider-cost accounting. Current `ai_usage` aggregates cost by `(user_id, period)`; deletion/revoke currently removes that row, so it cannot be the durable global spend ledger. Stable operation correlation, UNKNOWN provider outcomes, immutable consent fence and final delivery fence remain absent from concrete storage adapters. Legacy APIs remain until caller/test migration and explicit retirement approval.

## 9. Cross-domain cleanup — critical extraction boundary

`revoke_privacy_consent(user_id)` and `delete_account_data(user_id)` directly mutate/delete rows across C1, P1, P2 and AI1, and also delete payment intent/recovery-confirmation rows. Account deletion additionally updates `subscriptions`; payment ledger rows are intentionally retained. This is a mixed-domain transaction today.

Target design:
1. lifecycle coordinator acquires the shared per-user generation fence and records durable close intent;
2. C1 writes revocation/deletion evidence and tombstone receipt;
3. P1/P2/AI1 cleanup runs through separate context-specific adapters with bounded, replayable steps;
4. PAY1 handles only explicitly authorized payment-side cleanup; retained accounting evidence is not erased;
5. OPS1 records operation progress, unknown steps, audit and operator review;
6. final postconditions verify no deleted generation data can be resurrected after backup restore.

No current function-level SQL inventory proves this saga exists; it is a required replacement, not a description of current behavior.

## 10. Contract routing crosswalk

| Existing SQL area | Migration contract | Required predecessor / dependency |
|---|---|---|
| connection, placeholder adaptation, schema receipts, runtime readiness | S0 | first; no product migration before schema baseline |
| consent projection and evidence | C1 | S0; lifecycle fence / OPS1-F for revoke and generation creation |
| diagnostic/profile/snapshot/plan/task | P1 | S0 + C1 + OPS1-F |
| expenses/reminder settings and task reminder queue | P2 | S0 + C1 + OPS1-F + P1 |
| invoices, payments, subscriptions, refunds, chain audit | PAY1 | S0; separate payment scope |
| AI quota/request/accounting/reconciliation | AI1 | S0 + C1 + OPS1-F + G42/G44 and owner decisions |
| lifecycle journal, mutex, deletion ledger, replay/close saga | OPS1-F / OPS1-C | OPS1-F before P1/P2/AI1 cutover; OPS1-C after concrete adapters |

The route above is an implementation dependency map, not approval of G34 or D-01–D-10.

## 11. Findings / unresolved risks

1. `init_db` and `init_commercial_db` are schema-changing startup entrypoints. Readiness must become read-only; migrations need versioned receipts and explicit execution.
2. SQLite legacy money migration includes table rebuild, DROP and RENAME; PostgreSQL migration renames/converts columns and updates nulls. Both are data migrations, not startup checks.
3. `init_commercial_db` combines all bounded contexts and executes reminder/task/subscription backfills in one initializer/transaction.
4. `revoke_privacy_consent` and `delete_account_data` are cross-domain, user_id-only mutations without the generation mutex, durable close journal or deletion-ledger receipt.
5. Current SQL ownership predicates are predominantly `user_id`-based; generation scoping requires schema keys/FKs plus query and join rewrites, not only new Python Protocols.
6. Reminder due queues do not carry a generation-bound durable lease or delivery authorization.
7. AI request and usage ledgers do not yet implement the independent global accounting ledger and full UNKNOWN/reconciliation lifecycle described by G41–G44.
8. `get_operational_queue_summary` is a cross-domain read projection; it must not become an owner of the source tables.
9. Dynamic SQL in initializer, cleanup loops and queue summary requires allowlisted identifiers plus AST-based review; parameter binding alone does not secure dynamic table/column names.
10. This inventory does not establish SQLite/PostgreSQL parity, migration correctness, concurrency safety or runtime absence of untracked SQL callers.

## 12. Verification status and restrictions

- Source blobs checked against the G82 base commit; no code changes were made to application modules.
- No tests, Python compile, GitHub Actions, runtime, DB connection, SQL read, DDL, DML, migration, Neon, Infrlo, Telegram, provider, production or deployment action was performed.
- No secrets were read or changed.
- PR workflow was not changed; no PR was merged/retargeted/closed.
- Old Infrlo SQLite data remains outside migration scope.
- G34 and D-01–D-10 remain OPEN; no owner approval is inferred.
- Release remains **NO-GO** until concrete adapters, owner decisions, isolated DB parity, integration/regression and release evidence are complete.
