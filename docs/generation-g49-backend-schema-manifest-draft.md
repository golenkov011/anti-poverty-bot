# G49 — backend-specific schema manifest draft and parity findings

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: draft only. Полный machine-readable column inventory подготовлен из текущих DDL исходников; live catalog не инспектировался, миграции не утверждены, tests/Actions/DB не запускались.

## 1. Артефакты и evidence

Создан machine-readable draft:
- `docs/schema-manifests/schema-current-draft-v1.json`
- blob SHA: `ceeee2212a9e18cfd3a3e78e811366f9f26c7be3`
- 25 persistent tables;
- 181 declared columns;
- 9 named indexes;
- 2 backend-specific core table definitions.

Source blobs:
- `storage.py`: `c09a051b452123071991cea517d53b124185d91b`;
- `commercial_storage.py`: `b0a823cebfc5ed294a3828258175a1f857768c2e`;
- ownership reference G25: `d2ca5a3b53655f27f58bd1c3bd99ab20b9d7e355`.

The JSON is a source-derived draft, not an exact live schema manifest. It records declared types, declared NOT NULL, primary keys, defaults, ownership proposal, index definitions and known backend effective-nullability differences.

## 2. Schema shape

### Core tables — separate backend declarations

**user_answers**
- SQLite: `user_id INTEGER PRIMARY KEY`; five money fields are INTEGER NOT NULL DEFAULT 0; four flags INTEGER NOT NULL DEFAULT 0; `income_stability TEXT NOT NULL DEFAULT 'stable'`; `current_step TEXT NOT NULL DEFAULT 'start'`.
- PostgreSQL: `user_id BIGINT PRIMARY KEY`; five money fields BIGINT NOT NULL DEFAULT 0; four flags BOOLEAN NOT NULL DEFAULT FALSE; remaining text fields same logical defaults.
- Exact fields are represented in JSON.

**diagnostic_progress**
- SQLite: `user_id INTEGER PRIMARY KEY`, `answers_json TEXT NOT NULL`, `current_step TEXT NOT NULL`.
- PostgreSQL: `user_id BIGINT PRIMARY KEY`, remaining columns same.

The JSON records these core backend differences explicitly. `storage.SCHEMA_VERSION = 2` remains a diagnostic payload version, not physical DB version.

### Commercial tables

`commercial_storage.py:init_commercial_db()` declares 23 tables using a shared SQL statement list for both backends. Declared types include BIGINT, INTEGER and TEXT. SQLite applies affinity rules; PostgreSQL enforces native BIGINT/INTEGER/TEXT types. The full 23-table column inventory is in the JSON file.

No foreign key or CHECK constraints were found in the current CREATE TABLE statement list. This is a source statement finding only, not a proof that no live DB has additional constraints or externally managed objects.

## 3. Critical SQLite/PostgreSQL parity issue: primary key nullability

Static source comparison exposed a material backend difference:

- PostgreSQL PRIMARY KEY always enforces NOT NULL.
- In ordinary SQLite rowid tables, a non-INTEGER PRIMARY KEY declaration can permit NULL unless NOT NULL is explicitly declared (or a stricter table mode/definition changes the behavior).
- Many commercial DDL columns are declared as TEXT PRIMARY KEY or BIGINT PRIMARY KEY without explicit NOT NULL.
- The manifest therefore distinguishes `declared_not_null` from `effective_not_null.sqlite` and `effective_not_null.postgres`.

<badge color="warning">22 potential parity mismatches</badge>

The draft identifies 22 primary-key columns with a SQLite/PostgreSQL effective nullability mismatch:

- `payment_intents.payload`
- `payment_user_locks.user_id`
- `payments.charge_id`
- `telegram_subscription_chains.initial_charge_id`
- `subscription_cancel_confirmations.initial_charge_id`
- `confirmed_payment_reviews.charge_id`
- `telegram_payment_events.charge_id`
- `payment_recovery_confirmations.charge_id`
- `subscriptions.user_id`
- `financial_snapshots.snapshot_id`
- `action_tasks.task_id`
- `task_schedule_events.event_id`
- `action_plan_revisions.plan_id`
- `plan_diagnostic_links.plan_id`
- `user_reminders.user_id`
- `task_reminders.task_id`
- `ai_consents.user_id`
- `privacy_acceptances.user_id`
- `terms_acceptances.user_id`
- `expense_breakdowns.user_id`
- `ai_request_reconciliation_confirmations.request_id`
- `ai_requests.request_id`

This is a source-level risk assessment, not a claim that NULL values exist in any database. It should be treated as a release-blocking schema parity item. A future migration proposal should explicitly add NOT NULL or use a backend-equivalent table definition, but only after data profiling, owner approval, recovery plan and separate authorization. No automatic alteration is permitted.

`user_answers.user_id` and `diagnostic_progress.user_id` use exact SQLite INTEGER PRIMARY KEY and are rowid-backed; their effective nullability is represented as true in both backend profiles. Composite `ai_usage(user_id, period)` columns are explicitly NOT NULL in source, but the table remains quarantined for ownership/accounting reasons.

## 4. Nine named indexes

The draft records all nine indexes:

1. `idx_subscription_chains_user_state` — non-unique, (user_id, state)
2. `idx_subscription_chains_user_payload` — non-unique, (user_id, invoice_payload)
3. `idx_subscription_chains_last_charge` — non-unique, (last_charge_id)
4. `idx_telegram_payment_events_status_received` — non-unique, (status, received_at)
5. `idx_task_schedule_events_user_task` — non-unique, (user_id, task_id, created_at)
6. `idx_action_plan_revisions_previous` — unique partial, previous_plan_id IS NOT NULL
7. `idx_plan_diagnostic_links_user` — non-unique, (user_id, recorded_at)
8. `idx_task_reminders_due` — non-unique, (enabled, next_at)
9. `idx_action_tasks_supersedes` — unique partial, supersedes_task_id IS NOT NULL

The last index is created in the additive migration section after `action_tasks.supersedes_task_id` is added. It is not in the initial CREATE TABLE statement array.

Implicit PK/UNIQUE indexes and SQLite autoindexes are not listed as named indexes. They must be compared separately from catalog metadata in a future read-only inspection.

## 5. Migration and schema versioning findings

Current startup code still performs schema mutation:
- `storage.init_db()` creates core tables and invokes money migration;
- SQLite legacy money migration creates `user_answers_v2`, copies data, drops `user_answers`, and renames the staging table;
- PostgreSQL legacy money migration renames and alters columns in place;
- `commercial_storage.init_commercial_db()` creates tables/indexes, performs additive ALTER TABLE operations and backfills, then commits.

G46's future registry/checker contract is not implemented. The current initializers must not be used as a readiness checker because they can mutate schema/data.

`user_answers_v2` is a transient migration object, not one of the 25 persistent table entries. If found outside an active, reviewed migration, classify as PARTIAL_MIGRATION/DRIFT and stop; never drop it automatically.

## 6. Ownership and quarantine

The JSON attaches provisional ownership labels from G25. They are proposals, not migration approval:
- PRODUCT: profile, diagnostic, plans, reminders, expense report;
- PAYMENT: payment evidence, intents, subscription chains, entitlement projection;
- CONSENT_EVIDENCE: current mutable acceptance projections pending immutable event ledger;
- MIXED_QUARANTINE: `ai_usage`, `ai_requests`, `ai_request_reconciliation_confirmations`; `ai_consents` also remains in quarantine due mutable projection semantics.

Do not backfill any quarantined table. Do not treat a current consent projection as append-only evidence. Global provider accounting from G42 still needs its own physical ledger design after D-02; do not silently reuse `ai_usage`.

## 7. Known limitations

1. The manifest is based on current source DDL, not a live SQLite/PostgreSQL catalog.
2. PostgreSQL commercial schema uses same statement strings as SQLite, but physical catalog normalization and SQLite affinity semantics are not interchangeable.
3. PK/NULL parity needs explicit migration design and test evidence.
4. No FK/CHECK constraints are currently declared in the inspected table DDL; future approved schemas may add them.
5. The nine named indexes are inventoried; implicit indexes and full backend catalog metadata remain unverified.
6. Runtime-generated SQL, externally provisioned objects, triggers/views and actual schema drift are not proven absent.
7. G34 and D-01/D-02/D-03/D-05/D-08/D-09/D-10 remain unresolved prerequisites.
8. No tests were run; no live DB was queried.

## 8. Next step — G50

Prepare a **schema parity remediation proposal**, not code or DDL:
- define explicit NOT NULL requirements for every primary key and candidate unique key;
- compare all logical types/defaults/constraints between SQLite and PostgreSQL;
- determine whether any current schema needs a data quarantine path before NOT NULL enforcement;
- define safe expansion and recovery steps;
- ensure all 22 PK nullability risks are covered by explicit acceptance criteria;
- keep AI tables and consent history in quarantine;
- reconcile G42 provider accounting physical objects only after D-02 approval.

No DB connections, DDL/DML, migration, tests, Actions, production changes, deployment or PR workflow changes in G50.
