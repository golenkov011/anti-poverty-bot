# G358: consent-fenced adaptive calendar rebalancing

Date: 2026-12-28

## Problem

The `/calendar` handler performed a paid-access preflight, then called the legacy `rebalance_overdue_tasks` storage function outside USER_DATA. A privacy revoke or subscription expiry could race between the preflight and the schedule mutation.

## Change

- Added `rebalance_overdue_tasks` to `UserDataPaidFollowupCapability`.
- SQLite implementation reuses the canonical `task_schedule.rebalance_overdue_tasks_in_transaction` algorithm inside the caller-owned USER_DATA transaction.
- The operation requires the same-user Authorization Fence first, exact current privacy version, unblocked fence, and active unexpired subscription through the existing `_has_paid_access` guard.
- `/calendar` now executes adaptive rebalance through the USER_DATA UoW before loading the calendar. The final Telegram response is still guarded by `authorize_sensitive_data_delivery`.
- The legacy storage function remains defined for compatibility; the inspected `/calendar` handler no longer calls it.

## Tests authored

Added four test functions in `tests/test_paid_followup_uow.py`:
- overdue unlocked task is moved forward, with its reminder and schedule event updated atomically;
- missing privacy consent;
- blocked Authorization Fence;
- inactive paid subscription;
- missing fence lock.

The parameterized fail-closed test covers three denied-access states, so the file contains five additional pytest cases across four new test functions.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
