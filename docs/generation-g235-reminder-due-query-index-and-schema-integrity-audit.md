# G235 — Reminder Due-Query Index and Schema Integrity Audit

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Type: read-only static source/DDL/query review.

## Exact source baseline

- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`
- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `main.py`: `64856fc238d3542f00304d78e63886ea6d90741c`

## Scope

Compared reminder table/index declarations in `init_commercial_db()` with the due-list, eligibility re-check and schedule-advance SQL used by `reminder_worker()`. This is source-level evidence only; no live schema/catalog or query plan was inspected.

## Source-confirmed schema

The current initializer declares:

- `user_reminders`: `user_id` primary key; `enabled`, `next_at`, `updated_at`, interval and local-time settings. No explicit secondary index is declared for `(enabled,next_at)` or `next_at`.
- `task_reminders`: `task_id` primary key; `user_id`, `enabled`, `next_at`, `last_sent_at`.
- One explicit task-reminder due index:
  `idx_task_reminders_due ON task_reminders(enabled,next_at)`.
- The initializer's shown `CREATE TABLE` declarations do not declare foreign-key constraints between `task_reminders` and `action_tasks`, or between reminder tables and `user_reminders`. This does not establish whether an already-existing live database has additional constraints from other migrations or manual changes.

The initializer also performs a task-reminder backfill from open `action_tasks` rows using `ON CONFLICT(task_id) DO NOTHING`, then commits its schema/backfill work. This is part of startup initialization, not a separately versioned reminder migration in the inspected source.

## Query-to-index mapping

| Path | SQL shape | Source index support |
|---|---|---|
| Ordinary due list | `user_reminders WHERE enabled=1 AND next_at<=? ORDER BY next_at LIMIT ?` | No matching secondary index is declared in the inspected initializer. The primary key is on `user_id`, not the due-time predicate/order. |
| Ordinary re-check | `user_reminders WHERE user_id=? AND enabled=1 AND next_at<=?` | Primary key on `user_id` supports the user lookup; due check is then evaluated for that row. |
| Task due list | `task_reminders tr JOIN action_tasks at ... JOIN user_reminders ur ... WHERE tr.enabled=1 AND ur.enabled=1 AND at.status='open' AND tr.next_at<=? ORDER BY tr.next_at,tr.user_id LIMIT ?` | `(enabled,next_at)` is a plausible leading access path for the task-reminder filter/order. Join lookups use declared primary keys `action_tasks.task_id` and `user_reminders.user_id`. Actual planner choice is unverified. |
| Task re-check | Exact task/user plus enabled/due filters and joins to task/user state | `task_reminders.task_id` and `user_reminders.user_id` primary keys support point lookups; task status and due predicates are then checked. |

## Findings

### G235-F01 — MEDIUM, candidate performance gap: ordinary reminder due scan

The ordinary due-list query filters and orders by `enabled,next_at`, but the inspected initializer declares no corresponding secondary index on `user_reminders`. On a growing reminder population this can require a table scan and/or sort. This is a query-plan risk, not proof of a current latency problem; no row counts, EXPLAIN output or benchmark were collected.

**Candidate remediation, not approved implementation:** evaluate a partial index for enabled rows ordered by due time, or a composite `(enabled,next_at)` index, against actual SQLite and PostgreSQL plans and write/update costs. Do not add an index solely from this static review.

### G235-F02 — LOW / UNVERIFIED: task due index exists in source, not proven live

The source defines `idx_task_reminders_due(enabled,next_at)`, which aligns with the leading due filter. The live test and production catalogs were not inspected, so successful application is not established. PostgreSQL and SQLite planner behavior and usefulness at realistic data volume remain unmeasured.

### G235-F03 — MEDIUM: reminder relation integrity is not declared in this initializer

The shown table declarations use primary keys but do not declare foreign keys for task/user reminder ownership. Runtime queries join by both task and user IDs, and writer functions generally insert/update both values. Nevertheless, the inspected DDL itself does not enforce referential integrity for these relationships. Existing databases may have additional constraints not visible here.

**Required evidence:** inspect live test-database constraints and indexes only after explicit database-operation approval; then test that task deletion/archive, user cleanup and reminder writes cannot leave or act on orphan/mismatched rows. Do not infer live integrity from this source snapshot.

### G235-F04 — HIGH, carried from G233: index optimization does not solve delivery correctness

The due-list queries are read-only candidate discovery. They do not atomically claim an occurrence or serialize consent/task-state checks with the Telegram send. The separate worker still has the consent race, multi-worker duplicate-claim risk and ambiguous Telegram outcome documented in G233. Adding an index cannot close any of those correctness gaps.

## Required acceptance evidence before changing schema

1. Capture SQLite and PostgreSQL `EXPLAIN` / `EXPLAIN ANALYZE` for both due-list queries using representative row counts and selectivity.
2. Compare candidate `user_reminders(enabled,next_at)` and partial-enabled index variants; record read improvement and write/storage overhead.
3. Confirm the task index is present in the isolated test database catalog before claiming it is applied.
4. Check whether any legacy rows or writer paths can create orphan/mismatched task reminders; verify with read-only integrity queries in an approved test environment.
5. Keep reminder occurrence claim/fencing, consent linearization and UNKNOWN recovery as separate release gates; an index-only patch must not be presented as a delivery-state-machine fix.
6. Verify SQLite/PostgreSQL parity and migration rollback/recovery before any schema change is proposed for approval.

## Decision and permission boundary

- No source change is proposed as already approved.
- No index/constraint/DDL change is authorized by this audit.
- No tests, compile, GitHub Actions, live database/Neon inspection, Telegram/provider calls, production change, deployment, merge or PR workflow operation was performed.
- Next safe work: reconcile the reminder schema/query inventory with the broader G233 delivery-state acceptance matrix and the existing G34/authorization-fence dependencies. Any live database catalog inspection or implementation requires separate explicit approval.
