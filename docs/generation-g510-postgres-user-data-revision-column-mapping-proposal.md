# G510 — PostgreSQL USER_DATA revision-column mapping proposal

Date: 2027-01-02  
Repository: golenkov011/anti-poverty-bot  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only source/schema mapping proposal. No executable DDL, migration, adapter, test, database access, or runtime wiring.

## 1. Purpose

G372 maps the PostgreSQL USER_DATA tables to the existing shared commercial DDL. That mapping predates the owner-approved SQLite revision migration O480-03. The SQLite schema now contains three additional revision counters required by paid-plan replacement and reminder scheduling:

- `action_tasks.task_revision`;
- `task_reminders.schedule_revision`;
- `user_reminders.schedule_revision`.

The PostgreSQL source-declared schema still omits these columns. A PostgreSQL premium-plan settlement adapter or reminder adapter must not be implemented against that incomplete shape, and must not silently omit revision increments.

This proposal records the PostgreSQL logical-to-physical mapping only. It does not authorize physical DDL or a migration.

## 2. Source evidence and authority

Inspected on the active integration branch:

- `commercial_storage.py`: base declarations in `init_commercial_db()`, premium-plan creation, task completion/rescheduling, reminder settings and scheduling writers;
- `task_schedule.py`: adaptive overdue-task rebalancing;
- `migrations/sqlite_reminder_source_revisions_v2.sql`: exact SQLite 1→2 revision migration;
- `docs/generation-g372-postgres-user-data-schema-sql-mapping.md`;
- `docs/generation-g372a-postgres-user-data-schema-decision-and-bootstrap-packet.md`;
- `docs/generation-g353-a4-5-3-fenced-premium-plan-creation.md`;
- `docs/generation-g481-o480-owner-approval-and-reminder-implementation-continuation.md`.

O480-03 was approved as exactly three SQLite columns, each `INTEGER NOT NULL DEFAULT 1`. Existing rows receive revision 1. G372A-05 establishes BIGINT for bounded integer counters in the PostgreSQL mapping and preserves existing commercial flag columns as INTEGER unless separately approved.

No live catalog or database was inspected. The mapping below describes the proposed PostgreSQL representation, not an installed schema.

## 3. Proposed PostgreSQL column mapping

| Table | Column | Proposed PostgreSQL type | Nullability/default | Invariant |
|---|---|---|---|---|
| `action_tasks` | `task_revision` | BIGINT | NOT NULL DEFAULT 1 | Positive signed 64-bit revision |
| `task_reminders` | `schedule_revision` | BIGINT | NOT NULL DEFAULT 1 | Positive signed 64-bit revision |
| `user_reminders` | `schedule_revision` | BIGINT | NOT NULL DEFAULT 1 | Positive signed 64-bit revision |

Recommended row-local constraint for each column: value >= 1. The adapter must reject overflow before incrementing; no wraparound, clamp, or reset is permitted.

The three columns are independent concurrency tokens. Do not merge them into one user-level revision or reuse task revision as reminder revision.

### 3.1 Existing-row initialization

For an additive PostgreSQL migration, existing rows must begin at revision 1, matching the SQLite migration's `NOT NULL DEFAULT 1` semantics.

Do not infer revision history from timestamps, reminder state, task status, plan IDs, or external-operation records. No existing PostgreSQL rows were inspected.

### 3.2 Unchanged action-plan revision table

`action_plan_revisions` is a separate plan-history/idempotency record, not a fourth revision counter. Preserve its existing declared shape:

- `plan_id TEXT PRIMARY KEY`;
- `user_id BIGINT NOT NULL`;
- `previous_plan_id TEXT NULL`;
- `source TEXT NOT NULL`;
- `created_at TEXT NOT NULL`;
- `previous_open_count BIGINT NOT NULL DEFAULT 0`;
- `previous_done_count BIGINT NOT NULL DEFAULT 0`;
- `new_task_count BIGINT NOT NULL DEFAULT 0`.

Preserve the existing unique partial index on non-NULL `previous_plan_id` if and when the full USER_DATA schema artifact is authored. Do not add a generic revision column to this table, and do not duplicate this table in a payment-specific migration.

## 4. Writer semantics that PostgreSQL adapters must preserve

The revision value changes only when the source operation changes the state represented by that revision. The following source behaviors are part of the compatibility contract.

### 4.1 `action_tasks.task_revision`

Increment by exactly one for each successful source mutation that invalidates a prior task snapshot:

- completion: `open → done`;
- manual reschedule when the guarded update actually changes the due date/lock state;
- adaptive overdue-task movement when the guarded update changes the due date;
- premium-plan replacement when prior open/done tasks are archived.

A no-op, missing row, wrong owner, stale expected state, or failed compare-and-swap must not increment the revision. New tasks begin at 1 via the column default. The task status, owner, task ID and expected prior values remain in the update predicate as required by the source operation.

### 4.2 `task_reminders.schedule_revision`

Preserve the existing conditional increments:

- disabling an enabled reminder during task completion or plan replacement increments once;
- manual reschedule upsert increments when the reminder was disabled or `next_at` changes;
- adaptive reschedule increments when `next_at` changes;
- reminder-interval changes increment when a sent reminder's computed `next_at` changes;
- insertion starts at 1.

Do not increment merely because `last_sent_at` is cleared or `updated_at` changes if the source predicate does not increment for that mutation. Do not increment a disabled reminder in paths whose source predicate explicitly requires `enabled<>0` or `enabled=1`.

### 4.3 `user_reminders.schedule_revision`

Preserve the source upsert conditions:

- initial row insertion starts at 1;
- reminder enablement changes increment;
- computed `next_at` changes increment where the source upsert compares it;
- interval, IANA timezone, or daily-time changes increment in the settings helper;
- `updated_at` changing alone does not increment;
- when reminders are disabled, the settings helper preserves the existing `next_at` as specified by source behavior.

A PostgreSQL adapter must express these conditions atomically in the SQL update, not by an unlocked read followed by a write.

## 5. Transaction, ownership and locking requirements

These counters are consumed by the paid-plan/reminder concurrency contracts. A future adapter must:

1. use the caller-owned UoW connection and transaction;
2. lock the exact user's Authorization Fence first;
3. acquire any additional purpose-specific lock only in the approved order;
4. include exact user and record identity in every mutation predicate;
5. perform revision increment and the corresponding state change in the same SQL statement/transaction;
6. check affected-row counts and treat stale state as a conflict/no-op exactly as the source contract requires;
7. roll back the entire multi-table operation if any later write fails;
8. avoid independent `get_db()` connections and commits inside capabilities.

No revision counter authorizes external delivery by itself. Reminder occurrence identity and provider-effect lease/fencing remain separate owners under G469/O480 and the ExternalOperation contract.

## 6. Schema and implementation gaps

The shared PostgreSQL commercial DDL currently declares `action_tasks`, `task_reminders`, and `user_reminders` without these revision columns. Therefore:

- PostgreSQL `create_premium_plan` parity is blocked;
- PostgreSQL task mutation/rebalance parity is blocked;
- PostgreSQL reminder-settings and reminder-occurrence adapters are blocked;
- the narrow G506/G507 payment adapters remain source-only and must not be represented as a complete `PaymentSettlementCapability`;
- no builder or runtime path may expose these partial adapters as full PostgreSQL commercial support.

G372's ten-capability USER_DATA composition remains indivisible. Adding these three columns alone does not close the missing Authorization Fence/schema, adapter, capability-composition, migration-ledger, and PG17 integration gates.

## 7. Required future verification

Before PostgreSQL implementation can be accepted:

- compare the PostgreSQL schema artifact against the exact three-column mapping and existing table declarations;
- verify all three columns are BIGINT, NOT NULL, DEFAULT 1, and constrained to positive values;
- verify the existing `action_plan_revisions` shape and partial uniqueness contract remain unchanged;
- add fake-driver tests for each conditional increment and no-op path;
- add PostgreSQL 17 integration tests for insert defaults, increment boundaries, rollback, concurrent reschedule/complete and premium-plan replacement;
- verify maximum BIGINT behavior fails closed;
- run the complete USER_DATA and payment settlement suites only on an explicitly approved isolated test target.

No test execution or pass result is claimed by this document.

## 8. Non-actions and verdict

No executable DDL or migration was authored. No schema manifest, checksum, ledger, database, Neon, SQLite, Infrlo, provider, Telegram, GitHub Actions, runtime builder, production configuration, merge, or deployment was changed.

**Verdict:** this proposal closes the source-mapping question for the three revision columns at the logical level. PostgreSQL premium-plan settlement and reminder support remain unavailable until the separate physical schema, complete adapters, composition, and PG17 verification gates are approved and completed.
