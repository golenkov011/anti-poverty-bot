# Generation G352 — A4.5.2 atomic paid task carry-forward

Date: 2026-12-28

## Scope

Migrate `/carry_task` from the legacy direct-storage helper to the paid follow-up USER_DATA capability, preserving its archive and duplicate-prevention semantics.

## Implemented

- Extended `UserDataPaidFollowupCapability` with `carry_forward_archived_task`.
- SQLite adapter requires the same-user Authorization Fence lock, current privacy-consent version, active unexpired subscription and unblocked fence in the same transaction.
- Preserved behavior:
  - only a 32-character hexadecimal archived task ID is accepted;
  - only an owned task with status `archived` can be carried;
  - a current open/done plan must exist;
  - duplicate title in the current plan is rejected case-insensitively after trimming;
  - the copied task is open, schedule-locked, assigned to the active plan, and references the archived source through `supersedes_task_id`;
  - its task reminder is created in the same transaction;
  - repeated carry-forward is rejected by the current-plan duplicate check.
- `/carry_task` now calls the capability through the USER_DATA UoW after its friendly preflight check; the capability performs the authoritative atomic recheck.
- Removed the now-unused legacy carry-forward import from `commercial.py`. The legacy helper itself remains in `commercial_storage.py` for compatibility and separate dead-code review.

## Tests authored

New file: `tests/test_paid_task_carry_forward_uow.py`.

Five test functions cover eight execution cases:
- successful copy into the active plan and atomic reminder creation, including repeat rejection;
- missing privacy consent, blocked fence and missing entitlement;
- duplicate title rejection;
- invalid or missing archived task;
- same-user fence lock order.

Tests have not been executed.

## Verification and limitations

- Source and tests only; no DDL or migration.
- Existing `action_tasks` and `task_reminders` schema reused.
- No PostgreSQL adapter; USER_DATA remains fail-closed on PostgreSQL.
- No local pytest, lint, build or runtime verification.
- No production database, Telegram API, provider call, merge or deployment.

## Commits

- Regression tests: `81c2f2c09122c3d7f750af32cd959631e096abf8`
- Capability contract: `9b5ca074cf9f2e978fb5beecc0c27cfccd3ba36e`
- SQLite implementation: `7082edeb7c323bdf0527ca0b80c9cc3ff2193048`
- Handler integration: `8275211f6ef9c8730ea3e913ee9a2825fce735c4`
- Legacy plan compatibility correction: `4672bd3e42e818c8260ca5ce30b7a29cc160c631`
- Repeat regression: `0ccc4cab0fbd2ed41e87a9e148ad19fba50b740e`
- Import cleanup: `97c7f2479d708fa17c0c7c089b3c764cd7a53ce1`
- Production-schema fixture alignment: `42282c7091939daed51972dfc53d5d3da36c1cd6`
