# G119 — direct SQL and table ownership audit

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** READ-ONLY SOURCE/DDL AUDIT / FINDINGS OPEN / NO SOURCE CHANGES  
**Основание:** G24/G25, G54, G115–G118, approved A2/B3 and D-03 model C.

## 1. Purpose and scope

G119 проверяет, где в текущей ветке реально выполняются SQL-запросы, какие таблицы создаются и изменяются, какие пользовательские данные остаются привязаны только к user_id, а также насколько function-to-table manifest отражает динамические SQL-операции.

Проверялись исходники и статические JSON-манифесты в GitHub branch/ref. Это не подключение к БД и не проверка фактической схемы/данных.

Не выполнялись: production/test DB reads or writes, Neon/Infrlo access, migrations, compile, tests, GitHub Actions, Telegram API, deployment, merge or PR workflow changes.

## 2. Source snapshot

| Файл | Blob SHA | Роль |
|---|---|---|
| storage.py | c09a051b452123071991cea517d53b124185d91b | core profile/progress SQL |
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e | commercial DDL and SQL CRUD |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | Telegram handlers/callers |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 | paid features, AI, reminders, payment handlers |
| generation_profiler.py | 45b41119ffbf953a2ca720131ef499d85f626a8e | opt-in read-only schema/aggregate profiler |
| generation-function-table-manifest.json | 557acb4f11775682713730859655586932706a3d | function-to-table static manifest |
| generation-g24-table-coverage-gap-report.json | 976e526e05a0198c7071f1cc4e15b455e69f9308 | previous table coverage findings |
| generation-g25-table-ownership-manifest.json | d2ca5a3b53655f27f58bd1c3bd99ab20b9d7e355 | provisional table ownership proposal |
| generation-g54-caller-context-propagation-matrix.json | a3d3d098596e01ec71d072239bd4268b3213db2f | 140 caller propagation rows |

These SHAs identify the audited snapshot only. Re-fetch before any future patch.

## 3. Direct SQL execution surface

### 3.1 Runtime storage boundary

Static scan of the current application Python source found SQL execution concentrated in:
- storage.py: core user profile and unfinished diagnostic progress;
- commercial_storage.py: commercial schema and persistence;
- tools/generation_profiler.py: explicit diagnostic-only read queries guarded by read-only connection checks.

No execute/executemany/executescript or direct SQLite/PostgreSQL connection calls were found in the reviewed application/caller modules bot.py, commercial.py, main.py, diagnostic.py, financial_tools.py, ai_assistant.py, generation_repository.py, product_repository.py, external_operation.py, external_operation_repository.py, external_operation_coordinator.py, reminder_repository.py and inspected pure contract/port modules.

This is a lexical/static source scan, not proof against dynamic imports, runtime monkey-patching, uninspected third-party code or all test-only helpers. The two storage modules remain the main application SQL boundary.

### 3.2 Core storage SQL

storage.py creates/uses:
- user_answers: primary key is user_id; profile UPSERT updates the row by user_id;
- diagnostic_progress: primary key is user_id; save/read/delete operations are keyed by user_id;
- user_answers_v2: temporary migration/intermediate table used by SQLite money-schema migration.

The normal profile and progress queries do not accept UserDataContext and do not constrain an active generation. This is a legacy user-scoped persistence path. It must not be mistaken for generation-scoped storage merely because generation Protocols exist elsewhere.

### 3.3 Commercial DDL inventory

commercial_storage.py:init_commercial_db creates 23 commercial tables:

| Proposed logical owner | Tables | Count |
|---|---|---:|
| PAYMENT | payment_intents, payment_user_locks, payments, telegram_subscription_chains, subscription_cancel_confirmations, confirmed_payment_reviews, telegram_payment_events, payment_recovery_confirmations, subscriptions | 9 |
| PRODUCT | financial_snapshots, action_tasks, task_schedule_events, action_plan_revisions, plan_diagnostic_links, user_reminders, task_reminders, expense_breakdowns | 8 |
| CONSENT_EVIDENCE | ai_consents, privacy_acceptances, terms_acceptances | 3 |
| MIXED / unresolved | ai_usage, ai_request_reconciliation_confirmations, ai_requests | 3 |

Together with user_answers, diagnostic_progress and migration-only user_answers_v2, this accounts for the 26 distinct existing table names in G24.

Important: this is a logical grouping aligned to G25; it does not change the actual source initializer's single init_commercial_db function classification. G24 already warned that classifying the initializer as PAYMENT incorrectly makes every table created by it appear payment-owned.

## 4. Critical SQL and ownership findings

### F-119-01 — generation-owned tables are physically user-scoped in current DDL

**Severity:** CRITICAL  
**Evidence:** storage.py DDL and queries; commercial_storage.py DDL for the eight PRODUCT tables.

The existing product tables have no generation_id column in the reviewed DDL. Examples:
- user_answers and diagnostic_progress: primary key user_id;
- financial_snapshots: snapshot_id primary key plus user_id;
- user_reminders and expense_breakdowns: user_id primary key;
- action_tasks, task_reminders, task_schedule_events, action_plan_revisions and plan_diagnostic_links: entity ID primary key plus user_id, but no generation owner.

**Impact:** current row ownership cannot distinguish two successive generations of the same Telegram user. A generation-aware application Protocol does not alter this physical schema.

**Target:** generation-owned tables must carry exact generation_id, use composite owner keys/foreign keys and be accessed through immutable UserDataContext. The specific key/constraint contract remains subject to D-07/D-08 and schema approval.

### F-119-02 — two generic deletion loops use dynamic table names

**Severity:** CRITICAL / manifest and deletion-scope risk  
**Evidence:** commercial_storage.py:revoke_privacy_consent and commercial_storage.py:delete_account_data.

Both functions iterate a Python tuple of table names and execute SQL using f-string DELETE FROM {table} WHERE user_id=?. The exact table names therefore do not appear as literal identifiers in the SQL statement. A simple SQL-text scanner and the current function-to-table manifest can undercount these dependencies unless the tuple is parsed as part of the call graph.

The revoke loop includes the following 16 user-scoped tables:
- privacy_acceptances, user_answers, diagnostic_progress, financial_snapshots;
- plan_diagnostic_links, task_reminders, task_schedule_events, action_tasks;
- action_plan_revisions, user_reminders, ai_consents, ai_usage;
- ai_requests, expense_breakdowns, payment_intents, payment_recovery_confirmations.

It first separately deletes ai_request_reconciliation_confirmations linked through ai_requests.

The account-deletion loop includes 17 tables:
- task_reminders, task_schedule_events, action_tasks, plan_diagnostic_links;
- action_plan_revisions, user_reminders, ai_consents, ai_usage;
- ai_requests, terms_acceptances, privacy_acceptances, expense_breakdowns;
- payment_intents, payment_recovery_confirmations, financial_snapshots;
- diagnostic_progress, user_answers.

It separately deletes ai_request_reconciliation_confirmations associated with the user's AI requests and updates subscriptions to cancelled/auto-renew disabled. It intentionally retains the payment ledger.

**Manifest implication:** revoke_privacy_consent and delete_account_data have table lists in the manifest, but the dynamic deletion-loop table sets are not fully represented there. The manifest's tables arrays list only some statically visible references. The full loop table lists must be added to a reconciled source-of-truth inventory before any migration/ownership decision.

### F-119-03 — revoke and account deletion currently erase legacy snapshots

**Severity:** CRITICAL / A2 interaction  
**Evidence:** both dynamic deletion loops include financial_snapshots.

Current source deletes all user-scoped financial_snapshots as part of privacy revoke and account deletion. A2, however, approves isolating/archive of legacy snapshots lacking generation evidence, with later deletion/anonymization under a separately approved retention schedule.

**Required reconciliation:** once the archive exists, the generic runtime cleanup must not accidentally delete archived legacy rows ahead of the approved retention schedule. The future workflow must distinguish:
1. active generation-scoped product snapshots;
2. A2 quarantined legacy archive;
3. any legally required deletion exception that may override retention.

No archive currently exists as a result of this audit. No production rows were inspected.

### F-119-04 — consent tables are mutable user-keyed rows, not event evidence

**Severity:** HIGH  
**Evidence:** DDL for privacy_acceptances, ai_consents, terms_acceptances.

Each is keyed by user_id and stores a current acceptance/consent state. Privacy acceptance is overwritten by UPSERT. Revoke deletes the privacy row. This does not implement B3 append-only accepted/revoked events, per-subject ordering, exact event identity or a separately governed deletion receipt.

AI consent is a separate consent category and must not be silently merged with general privacy consent. Its policy/version/event contract still needs explicit treatment.

### F-119-05 — AI tables have unresolved mixed ownership and dynamic cleanup coupling

**Severity:** HIGH / D-05 dependency  
**Evidence:** G24 overlap report, G25 provisional ownership manifest, current DDL and cleanup loops.

- ai_usage contains per-user period counts/tokens/cost and is referenced by both quota/spend and AI request settlement flows.
- ai_requests stores user-bound request reservations and statuses.
- ai_request_reconciliation_confirmations stores operator reconciliation metadata keyed by request ID rather than user ID.
- revoke_privacy_consent and delete_account_data delete user AI requests and linked operator reconciliation rows; both loops also delete ai_usage.

G25 marks these tables MIXED_QUARANTINE / blocked pending D-05 and D-02. Do not backfill or assign generation ownership until global provider spend, per-user quota, request lifecycle and operator evidence are separated and approved.

### F-119-06 — payment and product ownership must remain separate

**Severity:** HIGH / boundary protection  
**Evidence:** G25 and payment DDL/functions.

Payment tables contain user_id for customer/account association, but their identity and integrity are anchored to charge IDs, invoice payloads, subscription chains, payment intents and payment events. G25 classifies them as PAYMENT bounded context and requires keep_separate.

Do not add product generation_id to payment ledger/charge identity merely because the same Telegram user owns both. Entitlement checks for product access must consume verified subscription state without making payment records generation-owned.

Current account deletion retains the payment ledger and marks subscription cancelled. Exact retention and treatment of payment review/event/chain rows remain subject to legal and owner decisions; this audit does not conclude that any retention is legally required.

### F-119-07 — schema DDL lacks declared foreign-key relationships

**Severity:** HIGH / referential integrity gap  
**Evidence:** static scan of current storage.py and commercial_storage.py DDL found no FOREIGN KEY or REFERENCES declarations.

Several relationships are therefore enforced by application-level SQL and identity conventions, for example task-to-reminder, plan-to-task, snapshot-to-plan, and AI request-to-operator reconciliation record.

**Impact:** orphan prevention, generation ownership propagation and deletion ordering are not physically enforced by FK constraints in the reviewed schema. This does not prove that the database has no additional constraints beyond source DDL; actual DB schema was not inspected.

**Target:** schema design must specify composite owner FKs and intentional ON DELETE behavior where appropriate, plus unique indexes and migration validation. No DDL change is authorized.

### F-119-08 — initializer classification is not table ownership

**Severity:** HIGH / inventory accuracy  
**Evidence:** init_commercial_db is one function that creates PAYMENT, PRODUCT, CONSENT_EVIDENCE and MIXED tables. G24 already records overlap tables action_tasks, task_reminders, user_reminders, ai_usage and subscriptions.

**Impact:** deriving owner class from function class incorrectly classifies schema initialization and obscures mixed ownership. The table-level manifest G25 is the correct provisional place for one owner proposal per table, but it remains unapproved for blocked/review/new entries.

### F-119-09 — profiler SQL is explicitly read-only but can inspect aggregate data

**Severity:** MEDIUM / operational boundary  
**Evidence:** tools/generation_profiler.py.

The profiler:
- requires SQLite PRAGMA query_only=ON or a PostgreSQL transaction reporting READ ONLY;
- inspects schema, columns, indexes, constraints and triggers;
- has opt-in aggregate queries for row counts, null-owner counts, distinct owner counts, duplicate candidate key groups and allowlisted timestamp min/max;
- does not return raw row payloads or user identifiers in its aggregate report.

This is not a production approval. The profiler must only receive an explicitly approved read-only connection and a reviewed manifest. It has not been run as part of G119.

## 5. Table-level disposition

| Table group | Current source state | Target treatment | Gate |
|---|---|---|---|
| user_answers, diagnostic_progress | user_id-keyed legacy product rows | generation-scoped profile/progress | D-07/D-08 + schema approval |
| financial_snapshots | user_id-keyed; deleted by revoke/delete loops | new generation snapshots + separate A2 legacy archive | A2 approved; retention/legal + schema/production approval |
| plan/task/reminder tables | user_id/entity keyed; no generation_id | generation-scoped product data | D-07/D-08 + schema approval |
| expense_breakdowns | user_id-keyed, expiry timestamp | generation-scoped paid report with approved retention | legal/owner + schema approval |
| privacy/AI/terms consent tables | mutable user_id-keyed rows | event evidence/projections, separate consent purposes | B3/D-03 + policy/legal decisions |
| AI usage/request/reconciliation | mixed owner semantics | split global spend, per-user quota, request lifecycle and operator evidence | D-05/D-02 |
| payment ledger/subscription/intent | payment context | keep separate; exact charge and chain identity | legal retention + existing payment controls |
| new generation/lifecycle tables | absent from current DDL | operational control plane | G34 and remaining D decisions + schema approval |

## 6. Required source-of-truth manifest corrections

Before implementation, the table inventory must:
1. Include literal table names from both dynamic deletion loops as explicit function references.
2. Distinguish SQL literal references from Python allowlisted dynamic table identifiers.
3. Record per-function operation types: CREATE, SELECT, INSERT, UPSERT, UPDATE, DELETE, JOIN, index creation and migration/backfill.
4. Record user scope, generation scope, payment identity, consent subject scope and operational scope separately.
5. Record whether each SQL operation is inside a transaction and whether it composes with other repositories.
6. Include DDL columns, primary keys, unique indexes, foreign keys, delete/update actions and supporting indexes.
7. Mark payment retention tables separately from product data removed during revoke/delete.
8. Add an explicit A2 archive exclusion rule to all generic deletion/cleanup inventories.
9. Treat dynamic SQL identifier allowlists as security-sensitive and verify every identifier against a fixed internal constant set.
10. Preserve G25 blocked/review/new status; do not convert provisional classifications into owner approvals.

## 7. Proposed acceptance tests (not created or run)

### SQL and ownership inventory
- SQL-01 every CREATE TABLE target is present exactly once in the table manifest.
- SQL-02 every literal FROM/JOIN/INTO/UPDATE/DELETE table reference is inventoried.
- SQL-03 every dynamic SQL table-name loop has an explicit, statically validated allowlist.
- SQL-04 manifest table/function coverage matches AST/source extraction for all storage functions.
- SQL-05 initializer function classification cannot overwrite per-table owner class.
- SQL-06 every table has one owner class or an explicitly blocked mixed quarantine state.

### Generation ownership
- OWN-01 every PRODUCT row has non-null generation_id.
- OWN-02 every product read/write/delete is fenced by exact user_id + generation_id.
- OWN-03 cross-generation joins and cascades are rejected.
- OWN-04 no generic cleanup path can read/delete A2 archive rows.
- OWN-05 no payment row receives product generation_id.
- OWN-06 AI mixed tables remain inaccessible to migration until split decision and schema contract close.

### Consent and deletion
- DEL-01 revoke appends B3 revoke evidence and blocks new authorizations under the D-03 lifecycle fence.
- DEL-02 legacy archive is not purged by ordinary revoke/account-delete cleanup.
- DEL-03 product generation rows are removed only under exact generation scope.
- DEL-04 account deletion retains only categories explicitly authorized by the final retention register.
- DEL-05 deletion receipt is emitted only after verified postconditions.
- DEL-06 dynamic deletion loop identifiers cannot be supplied by user input.

### Read-only profiler
- PROF-01 SQLite connection without query_only fails before inspection.
- PROF-02 PostgreSQL transaction not READ ONLY fails before aggregate queries.
- PROF-03 report contains no raw user IDs or row payloads.
- PROF-04 manifest identifier allowlist prevents SQL identifier injection.
- PROF-05 profiler invocation requires separate explicit target/connection authorization.

These are proposed test IDs only. No tests were added or run.

## 8. Open gates

| Gate | State |
|---|---|
| A2 legacy archive principle | APPROVED |
| B3 consent evidence principle | APPROVED |
| D-03 model C | APPROVED |
| G25 provisional ownership entries | NOT blanket owner approval |
| G34 lifecycle semantics | OWNER REVIEW PENDING |
| D-07/D-08 table backfill/legacy mapping | PENDING |
| D-05/D-02 AI mixed ownership split | PENDING |
| Legal retention and payment record treatment | PENDING LEGAL REVIEW |
| Final DDL/schema | NOT APPROVED |
| Source implementation | NOT APPROVED for these changes |
| Tests/Actions | not run; existing restrictions remain |
| Production data inspection/migration | NOT APPROVED |

## 9. Next documentation-only step

Prepare G120: a deterministic SQL operation matrix for the two storage modules, with each table's exact CREATE/SELECT/INSERT/UPSERT/UPDATE/DELETE operations, transaction boundary and current owner scope. This should reconcile the dynamic deletion loops and identify the complete caller migration set without changing source or running a profiler against any database.

## 10. Execution record

- Read-only review of source files and existing manifests completed for the exact SHAs in §2.
- Static direct-SQL scan performed; no database was connected.
- No source code, manifest, SQL/DDL, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
