# G234 — Archived Task Carry-Forward Uniqueness Constraint Verification

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Type: read-only source/DDL verification.

## Source baseline

- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17` (verify against GitHub blob SHA; canonical fetched SHA is `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`).

## Verified source facts

The current source contains:
- `action_tasks.supersedes_task_id` in the table definition.
- A compatibility initializer that adds `supersedes_task_id` if missing.
- A partial unique index:
  `CREATE UNIQUE INDEX IF NOT EXISTS idx_action_tasks_supersedes ON action_tasks(supersedes_task_id) WHERE supersedes_task_id IS NOT NULL`.
- `carry_forward_archived_task` inserts the new task with `supersedes_task_id=source_task_id`.
- The same function inserts the corresponding `task_reminders` row before committing the connection.

This confirms a source-defined uniqueness guard: one archived source task can be referenced by at most one carried successor, assuming the initializer has successfully applied the index in the active database.

## Updated G232 assessment

G232-F01 is narrowed:
- **Source-level constraint: VERIFIED.** The current initializer defines a partial unique index on non-null `supersedes_task_id`.
- **Live database application: NOT VERIFIED.** No database catalog was inspected and no migration/initializer was run.
- **Concurrent behavior: NOT VERIFIED.** No two-session SQLite/PostgreSQL test was run.
- The storage function handles an insert with `ON CONFLICT DO NOTHING` and returns `None` if the insert rowcount is not one. This appears designed to fail closed on a duplicate conflict, but concurrency semantics still require runtime proof.

## Remaining carry-forward risks

1. User authorization fence and account-close race remain unresolved.
2. The active plan is selected from the latest open/done task; concurrency with plan rebuild still needs proof.
3. Duplicate-title rule and schedule lock semantics need acceptance coverage.
4. New task and reminder insertion are in one transaction, but rollback and cross-backend parity remain untested.

## Release gate

Do not mark carry-forward concurrency as closed until:
- the live test database confirms the partial unique index exists;
- two concurrent insert attempts against the same source task produce exactly one successor on SQLite and PostgreSQL;
- the loser returns a controlled conflict result without leaving an orphan reminder;
- a crash/rollback test confirms task and reminder are atomic.

## Non-actions

No schema changes, migrations, database/Neon operations, source/test edits, compile, tests, Actions, Telegram/provider API calls, production changes, deployment, merge or PR workflow changes.
