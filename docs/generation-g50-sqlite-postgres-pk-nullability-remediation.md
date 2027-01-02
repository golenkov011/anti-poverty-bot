# G50 — SQLite/PostgreSQL primary-key nullability parity remediation proposal

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: proposal only. Не является разрешением на DDL, миграцию, live profiling, тесты, Actions или production changes.

## 1. Problem statement

G49 source-derived manifest выявил 22 коммерческих primary-key columns, где исходный DDL не содержит явного `NOT NULL`, а effective nullability SQLite rowid table может отличаться от PostgreSQL. PostgreSQL PRIMARY KEY гарантирует NOT NULL; SQLite гарантирует rowid-backed non-null для exact `INTEGER PRIMARY KEY`, но не для произвольных `TEXT PRIMARY KEY` / `BIGINT PRIMARY KEY` без явного NOT NULL.

Это не доказывает, что в любой существующей БД есть NULL keys. Это release-blocking parity risk, пока не выполнен отдельный read-only profile и не принят migration plan.

## 2. Scope — 22 columns

| Table | PK column | Declared type |
|---|---|---|
| payment_intents | payload | TEXT |
| payment_user_locks | user_id | BIGINT |
| payments | charge_id | TEXT |
| telegram_subscription_chains | initial_charge_id | TEXT |
| subscription_cancel_confirmations | initial_charge_id | TEXT |
| confirmed_payment_reviews | charge_id | TEXT |
| telegram_payment_events | charge_id | TEXT |
| payment_recovery_confirmations | charge_id | TEXT |
| subscriptions | user_id | BIGINT |
| financial_snapshots | snapshot_id | TEXT |
| action_tasks | task_id | TEXT |
| task_schedule_events | event_id | TEXT |
| action_plan_revisions | plan_id | TEXT |
| plan_diagnostic_links | plan_id | TEXT |
| user_reminders | user_id | BIGINT |
| task_reminders | task_id | TEXT |
| ai_consents | user_id | BIGINT |
| privacy_acceptances | user_id | BIGINT |
| terms_acceptances | user_id | BIGINT |
| expense_breakdowns | user_id | BIGINT |
| ai_request_reconciliation_confirmations | request_id | TEXT |
| ai_requests | request_id | TEXT |

Not in this list:
- `user_answers.user_id` and `diagnostic_progress.user_id` are exact SQLite INTEGER PRIMARY KEY and PostgreSQL BIGINT PRIMARY KEY.
- `ai_usage(user_id,period)` declares both key fields NOT NULL in source; it remains MIXED_QUARANTINE for separate ownership/accounting reasons.

## 3. Target logical invariant

For every logical primary key:
- all key columns are explicitly NOT NULL in the physical schema;
- key uniqueness matches across SQLite and PostgreSQL;
- duplicate and missing key rows are not silently rewritten;
- primary key value generation is explicit and domain-specific; no generic synthetic ID assignment;
- all references, indexes and child relationships preserve exact identity;
- a migration cannot discard custom triggers/indexes or unresolved audit/payment evidence.

The canonical manifest must represent explicit declared NOT NULL, effective backend nullability, primary key order and unique constraints independently.

## 4. Read-only preflight requirements

Before any migration is approved, a separate read-only profile must run against each target database and produce only aggregate evidence:

1. Per table: row count, NULL count for each key column, duplicate key-group count, minimum/maximum only where safe and relevant.
2. For composite keys: count rows with any null component and duplicate composite groups.
3. For each named index: exact existence, uniqueness, ordered columns and partial predicate.
4. For SQLite: table SQL, PK ordinal, table mode, implicit indexes, custom indexes/triggers, views referencing affected tables, foreign-key metadata and index origins.
5. For PostgreSQL: schema namespace, column types/nullability/defaults, PK constraints, dependent constraints/indexes, views/rules and triggers.
6. No raw key values, user_id, charge_id, request_id or financial row content in logs/reports.
7. No database writes, DDL, lock acquisition that changes persistent state, or automatic quarantine mutation.

Any metadata inspection failure => ERROR/FAIL CLOSED. Any non-zero null-key count or duplicate group => QUARANTINE + owner review. Never substitute empty string, zero, random UUID, generated Telegram ID or current timestamp for a missing identity.

## 5. Per-backend remediation strategy — future only

### SQLite

Proposed route: controlled table rebuild into an explicitly declared target schema, because ALTER support varies by SQLite runtime and the existing code already uses rebuild patterns for money migration.

Required safeguards:
- exact runtime SQLite version capability check, without guessing support;
- source schema snapshot and backup/recovery rehearsal;
- explicit allow-list of expected columns and constraints;
- preserve/verify every index, trigger, view dependency and FK behavior;
- if unknown custom objects exist, stop; never drop them;
- preflight proves zero NULL key rows and zero duplicate key groups;
- build shadow table with explicit NOT NULL and intended PK;
- copy rows transactionally with exact column list;
- verify source/target row counts and key invariants before swap;
- retain recoverable prior table until approved recovery window expires;
- if crash occurs, readiness returns PARTIAL_MIGRATION; no automatic cleanup/retry.

SQLite DDL transaction semantics and foreign-key behavior must be validated against the actual deployed runtime version and adapter implementation before approval.

### PostgreSQL

Proposed route:
- preflight NULL/duplicate checks;
- add/validate a temporary CHECK `column IS NOT NULL` only if migration review confirms a safe operational path, or use a direct SET NOT NULL after validated zero-null evidence;
- keep existing PK/unique constraints and dependent objects intact;
- perform changes in a transaction where supported and record migration checkpoints;
- inspect lock impact and execution window before migration;
- record exact migration ID and artifact checksum only after postconditions pass.

Do not assume PostgreSQL DDL is operationally harmless: lock duration and table scan cost require capacity/window review.

## 6. Row disposition policy

- NULL key rows: quarantine with opaque migration case ID and source table/key-field names only; preserve source row until owner/legal disposition.
- Duplicate key groups: quarantine all members of the group; do not choose a winner by created_at or arbitrary ordering.
- Payment/Telegram charge evidence: never delete or merge automatically; retain exact charge identity and require payment owner review.
- AI request/accounting/reconciliation rows: remain MIXED_QUARANTINE; do not repair identity or move cost counters before D-02/D-08/D-09.
- Consent projections: do not infer consent event history from current row; immutable consent ledger requires D-03.
- Product rows: no synthetic generation_id or identity assignment until D-07/G34 and source ownership mapping are approved.

Quarantine storage and retention itself require approved policy and must not become an unbounded shadow copy of personal financial data.

## 7. Required test/evidence matrix (not run)

1. Every one of the 22 SQLite PK columns rejects NULL after approved migration.
2. Every one of the 22 PostgreSQL columns remains NOT NULL.
3. Existing valid PK values and row counts preserved exactly.
4. Duplicate keys block migration without data loss.
5. NULL keys block migration and are not rewritten.
6. Partial unique indexes preserve exact predicates and behavior.
7. SQLite custom index/trigger/view dependencies are preserved or migration fails closed.
8. PostgreSQL dependent constraints/indexes remain valid.
9. Crash before copy, during copy, before swap, after swap and before registry update are recoverable.
10. Readiness reports PARTIAL_MIGRATION after incomplete migration.
11. Re-running completed migration is idempotent and checksum-bound.
12. SQLite and PostgreSQL logical contract vectors produce identical readiness outcomes.
13. AI/payment/consent quarantines are not bypassed by generic migration code.
14. Reports contain no personal identifiers or secrets.

Tests are proposed only; none were executed.

## 8. Release gates and decisions

- G34 lifecycle aggregate/state machine/procedure registry approval.
- D-02 global provider budget and UNKNOWN exposure.
- D-03 immutable consent evidence and policy version.
- D-05 in-flight revoke/delete ordering.
- D-07 generation identity/backfill decision.
- D-08 retention/access/deletion.
- D-09 provider evidence/correlation.
- D-10 delivery semantics/admin authority/audit.
- Explicit owner approval of the 22-column remediation, backend targets, migration window, quarantine policy and recovery rehearsal.
- Legal review where financial/payment/consent retention is implicated.

A green schema-parity test alone does not establish product release readiness.

## 9. Next step — G51

Prepare an object-by-object migration dependency graph for the 22 PK corrections and existing additive migrations. Identify table dependencies, indexes, backfills, source callers and rollback/recovery order. No implementation or DDL.

## 10. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
