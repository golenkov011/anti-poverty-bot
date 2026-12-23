# G47 — статический inventory существующей схемы и provisional ownership map

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: ограниченный static inventory по двум schema-owner модулям. Не является утверждённым physical manifest, не доказывает текущее состояние БД и не разрешает DDL/migration/runtime checks.

## 1. Evidence boundary

Проверены полные исходники:
- `storage.py` — SHA `c09a051b452123071991cea517d53b124185d91b`, 20,501 символ;
- `commercial_storage.py` — SHA `b0a823cebfc5ed294a3828258175a1f857768c2e`, 175,922 символа;
- G45 implementation gap matrix и G46 schema versioning/readiness contract.

В `storage.py` статически обнаружены декларации двух таблиц. В `commercial_storage.py` обнаружены декларации 23 таблиц, 9 именованных индексов и ALTER TABLE targets для семи таблиц. Это inventory деклараций в этих двух файлах, а не утверждение, что все DDL в репозитории исчерпываются ими. Остальные production modules, dynamic SQL, SQL assembled at runtime и backend-specific execution paths требуют отдельного полного прохода до статуса COMPLETE.

Состояние SQLite/Neon/Infrlo не проверялось. Данные не читались.

## 2. Schema declaration inventory

### 2.1 Core storage — `storage.py`

| Table | Наблюдаемая роль по DDL/коду | Provisional ownership | Статус |
|---|---|---|---|
| `user_answers` | Текущий финансовый профиль/ответы диагностики; SQLite INTEGER и PostgreSQL BIGINT/BOOLEAN варианты | PRODUCT | Declared; backend-specific type manifest нужен |
| `diagnostic_progress` | Незавершённый прогресс диагностики, answers_json/current_step | PRODUCT | Declared; payload version не равна DB schema version |

Дополнительные факты:
- `SCHEMA_VERSION = 2` в этом модуле используется для JSON payload диагностики, не для физической схемы БД.
- `init_db()` создаёт `user_answers` / `diagnostic_progress`, затем выполняет commit.
- legacy money migration для SQLite может перестраивать `user_answers`; PostgreSQL меняет типы/имена колонок. Для этой миграции есть отдельный opt-in `ALLOW_LEGACY_MONEY_MIGRATION=1`.
- SQLite migration проверяет неожиданные колонки, custom indexes/triggers и implicit indexes перед rebuild. Эти детали должны попасть в backend manifest/acceptance tests.
- В просмотренном коде нет общего physical schema registry.

### 2.2 Commercial storage — `commercial_storage.py`

| Table | Наблюдаемая роль по DDL/коду | Provisional ownership | Статус |
|---|---|---|---|
| `payment_intents` | Инвойсы/checkout intents | PAYMENT | Declared; additive columns |
| `payment_user_locks` | Сериализация checkout per user | OPERATIONAL / PAYMENT boundary | Review: lock infrastructure, не entitlement evidence |
| `payments` | Платёжные события/статусы | PAYMENT | Declared; additive status column |
| `telegram_subscription_chains` | Цепочки Telegram Stars recurring billing | PAYMENT | Declared |
| `subscription_cancel_confirmations` | Подтверждение отмены цепочки | PAYMENT | Declared |
| `confirmed_payment_reviews` | Ручной review подтверждённых payment events | PAYMENT | Declared |
| `telegram_payment_events` | Durable inbox событий Telegram Payments | PAYMENT | Declared |
| `payment_recovery_confirmations` | Подтверждение recovery/auto-renew состояния | PAYMENT | Declared; additive columns |
| `subscriptions` | Текущая entitlement projection | PAYMENT | Declared; additive columns |
| `financial_snapshots` | Снимки диагностических финансовых показателей | PRODUCT | Declared |
| `action_tasks` | Задачи плана действий | PRODUCT | Declared; additive columns and backfill |
| `task_schedule_events` | История изменения сроков задач | PRODUCT | Declared |
| `action_plan_revisions` | Версии/пересоздание планов | PRODUCT | Declared |
| `plan_diagnostic_links` | Связь плана с диагностическим snapshot | PRODUCT | Declared |
| `user_reminders` | Настройки пользовательских напоминаний | PRODUCT | Declared; additive columns |
| `task_reminders` | Напоминания по задачам | PRODUCT | Declared; backfill from open tasks |
| `ai_consents` | Mutable AI consent projection keyed by user_id | MIXED_QUARANTINE / CONSENT review | Not append-only evidence; do not treat as canonical consent history |
| `privacy_acceptances` | Текущая privacy acceptance projection | CONSENT_EVIDENCE candidate | Review: one row per user, not proven append-only history |
| `terms_acceptances` | Текущая terms acceptance projection | CONSENT_EVIDENCE candidate | Review: one row per user, not proven append-only history |
| `ai_usage` | User/period quota aggregate plus token/cost counters | MIXED_QUARANTINE | Explicitly quarantined by G25/G45 pending ownership split |
| `expense_breakdowns` | Сохранённый отчёт анализа расходов с expiry | PRODUCT | Declared; retention and deletion coupling require review |
| `ai_request_reconciliation_confirmations` | Admin AI request reconciliation evidence | MIXED_QUARANTINE / AI evidence review | Preserve unresolved evidence; retention/ownership unresolved |
| `ai_requests` | AI request reservation/status/usage/cost ledger | MIXED_QUARANTINE | Explicitly quarantined by G25/G45 pending approved mapping |

Counts from these two inspected modules: 25 declared tables (2 core + 23 commercial). These are source declaration counts, not counts read from a live database.

## 3. Provisional ownership rules

These classifications are a working map only; owner decisions and legal/retention review remain open.

- **PRODUCT** — profile, diagnostic progress/results, action plans, reminders, expense report. Must ultimately be generation-scoped and participate in close/delete lifecycle.
- **PAYMENT** — payment intents, Telegram charge/event evidence, subscription chains, entitlement state and payment recovery/review. Must remain separately auditable; account deletion must not erase legally/operationally required payment evidence without an approved policy.
- **CONSENT_EVIDENCE candidate** — privacy/terms acceptance projections. Existing one-row-per-user shape does not establish immutable event history or generation/policy binding.
- **OPERATIONAL / PAYMENT boundary** — `payment_user_locks` is concurrency infrastructure; its exact retention and ownership should be confirmed. It is not a payment or consent record.
- **MIXED_QUARANTINE** — AI usage/request/reconciliation and current AI consent projection until global provider accounting, per-generation quota, consent evidence, deletion/reconciliation and retention boundaries are approved.

No table is approved for automatic migration solely by this inventory.

## 4. Index inventory

Nine named indexes were found in `commercial_storage.py` declarations:

- `idx_subscription_chains_user_state`
- `idx_subscription_chains_user_payload`
- `idx_subscription_chains_last_charge`
- `idx_telegram_payment_events_status_received`
- `idx_task_schedule_events_user_task`
- `idx_action_plan_revisions_previous` (unique, partial)
- `idx_plan_diagnostic_links_user`
- `idx_task_reminders_due`
- `idx_action_tasks_supersedes` (unique, partial)

This is not a full index manifest: implicit primary-key/unique indexes, SQLite autoindexes, PostgreSQL constraint-backed indexes and any DDL outside the two inspected modules must be inventoried separately.

## 5. ALTER/backfill inventory

### Core storage

- `user_answers`: SQLite legacy table rebuild under explicit migration opt-in; PostgreSQL column rename/type conversion/default/nullability migration.
- `diagnostic_progress`: table created by initializer; JSON payload version is handled by application code.

### Commercial storage

Observed additive ALTER targets:
- `action_tasks`: `schedule_locked`, `plan_id`, `supersedes_task_id`;
- `user_reminders`: `interval_hours`, `timezone_name`, `daily_time`;
- `payment_recovery_confirmations`: `user_id`, `auto_renew`;
- `payment_intents`: `checkout_claimed_at`, `checkout_query_id`;
- `subscriptions`: `auto_renew`, `last_payment_charge_id`;
- `payments`: `status`;
- `ai_usage`: `input_tokens`, `output_tokens`, `cost_kopecks`.

Observed data changes in initializer:
- populate `task_reminders` from open `action_tasks` with conflict-ignore semantics;
- populate legacy `action_tasks.plan_id` using user_id + created_at;
- populate `subscriptions.last_payment_charge_id` from latest paid payment;
- add missing AI usage token/cost columns with defaults.

These operations are currently part of `init_commercial_db()` startup path. G47 records this as migration debt: future schema evolution must move to explicit versioned migrations and startup readiness must not silently mutate schema/data. This document does not modify that code.

## 6. Required/optional classification — not yet approved

No complete REQUIRED/OPTIONAL_WITH_FEATURE_FLAG classification is asserted here. Initial candidates for REQUIRED in a full commercial runtime include core profile/diagnostic tables, subscription/payment state and all product feature tables whose handlers/workers are enabled. But exact startup dependencies must be derived from callsites and feature flags, not inferred from table names.

The following must remain blocked pending decisions:
- AI tables and AI consent projection: MIXED_QUARANTINE;
- payment/user lock retention and payment evidence deletion: owner/legal review;
- consent history completeness and generation binding: D-03/D-08;
- product generation ownership and close/delete semantics: G34 + lifecycle adapter design.

A table may be structurally present but feature-ineligible; conversely a missing optional table is not safe unless the related handler, worker, scheduler and command are all explicitly disabled.

## 7. Completeness gaps before physical manifest

Before a manifest can be called complete, the next audit must:
1. Inspect every production Python module and any SQL/DDL resource for CREATE/ALTER/DROP/INDEX statements, including dynamic SQL and generated statements.
2. Enumerate all tables touched by SELECT/INSERT/UPDATE/DELETE/UPSERT, not only tables created in the two initializers.
3. Compare SQLite and PostgreSQL DDL branches column-by-column, including type, nullability, defaults, PK/unique/FK/check constraints and partial indexes.
4. Identify tables created externally or assumed to pre-exist.
5. Inventory triggers, views, sequences, extensions and backend-specific objects.
6. Reconcile this list with the current G25 ownership manifest and G36 decision register by exact object name.
7. Mark every unknown/mixed object QUARANTINED until owner decision.
8. Build deterministic canonical manifests and checksum only after the above is complete.

## 8. Acceptance criteria for next audit

These are planned checks, not executed tests:
- every production DDL callsite has a file/function/line reference;
- every SQL table reference maps to a known object or explicit external dependency;
- every declared object has one provisional ownership class and a recorded confidence level;
- SQLite/PostgreSQL differences are explicit;
- every ALTER/backfill is assigned a migration ID candidate and recovery strategy;
- no MIXED_QUARANTINE object is auto-backfilled;
- inventory completeness is measured against repository-wide static scan and manual review;
- no DB is connected and no runtime test is run during this static audit.

## 9. Constraints retained

- No changes to production, main, Infrlo production, Neon production branch or services.
- No DDL, DB reads, backfill, migration, deployment or backend switch.
- No GitHub Actions/runtime tests before 1 Jan absent separate explicit permission.
- No merge, PR retarget/close or Draft status changes.
- No paid services, billing changes or secrets access.
- No old Infrlo SQLite data migration.
- No removal, freezing or deferral of agreed product functionality.
- G34 and D-02/D-03/D-05/D-08/D-09/D-10 remain open; G47 does not approve them.

## 10. Next step

G48 — complete repository-wide static SQL callsite inventory and reconcile every table reference against this provisional map. Only after that can the team draft backend-specific schema manifests. Continue to treat this as static source work; do not run tests, Actions or connect to any database.
