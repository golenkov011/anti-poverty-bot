# G481 — O480 owner approval record and reminder implementation continuation

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 18f70ce926e5df113a7c36385e8d30b6fcf04918
Status: owner approvals recorded; source implementation proceeds in approved non-production boundary.

## 1. Owner approval

On 2026-12-30 the owner explicitly approved:
- O480-01 A: preserve `YYYYMMDD_NNN_short_slug` as canonical for new migrations; retain the exact G376 `g374_user_authorization_fence` key as a grandfathered exception; PostgreSQL grammar expansion remains a separately reviewed migration.
- O480-02 A: assign `20261230_001_sqlite_external_operation` to the immutable SQLite 0→1 artifact; preserve exact bytes and SHA-256 `611ecd2774083065c4eacace61c2417867bfc85e733bf009a573320bfabf5835`. This is source identity, not an applied receipt.
- O480-03 A: add the SQLite 1→2 revision migration with exactly three columns: `user_reminders.schedule_revision`, `task_reminders.schedule_revision`, `action_tasks.task_revision`, each `INTEGER NOT NULL DEFAULT 1`.
- O480-04 A: normal startup readiness is read-only and fail-closed; no startup DDL, DML, repair, backfill, or receipt insertion.

The same approvals are recorded in section 8 of G480.

## 2. Scope authorized for continuation

Continue source-controlled implementation and tests of the already owner-approved reminder occurrence + ExternalOperation architecture (G469), beginning with the smallest type-contract slice:
1. remove reminder-owned provider lease, fencing, attempt, dispatch and outcome types from the reminder occurrence contract;
2. define immutable occurrence identity/schedule snapshot and nullable-then-immutable ExternalOperation link;
3. add focused contract tests before changing implementation;
4. proceed to a fence-first REMINDER_DISPATCH UoW only after the DTO contract is coherent and tested.

The existing ExternalOperation domain state machine remains the sole provider-effect state machine. Do not invent a generation_id, use PAYMENT for reminders, or widen the PAYMENT-only adapter.

## 3. Explicit boundaries

This record authorizes source and test changes only. It does not authorize:
- any database access or migration execution, including disposable databases;
- production SQLite/PostgreSQL/Neon/Infrlo changes;
- Telegram/provider calls or worker activation;
- GitHub Actions runs;
- merge, deployment, or changes to `main`.

DDL for the new occurrence table remains a separate approval gate. PostgreSQL reminder dispatch remains disabled until its concrete adapter and independent-session parity are implemented and verified.

## 4. Verification discipline

Use test-first changes. Do not report tests as passing unless actually run. No local clone is available in this session; GitHub Actions quota must be checked after the expected reset date before requesting/running CI. No Actions run is authorized by this record.

## 5. Non-actions

No database was accessed. No migration was executed. No Telegram/provider call, Actions run, merge or deployment occurred.
