# G361: consent-fenced task schedule history reads

Date: 2026-12-28

## Problem

The `/task_history` handler read the task row and its schedule-change events through the legacy `get_task_schedule_history` function. A paid-access preflight and final delivery check existed, but the read itself was outside the same USER_DATA transaction as current consent and entitlement validation.

## Change

- Added immutable `TaskScheduleEventSnapshot` and `TaskScheduleHistorySnapshot`.
- Added `UserDataPaidFollowupCapability.get_task_schedule_history`.
- SQLite implementation requires the caller-owned USER_DATA transaction and same-user Authorization Fence first, then checks current privacy version, open fence and active/unexpired subscription using the shared paid-access guard.
- Query is scoped by both user and task ID. It returns the task plus its chronological schedule-change events as immutable snapshots.
- Added `commercial_storage.get_task_schedule_history_with_consent`.
- Migrated `/task_history` away from the legacy direct read. The handler retains the final privacy-delivery check before sending task title, status, due date or event history.
- The legacy `get_task_schedule_history` function remains for compatibility; the inspected `commercial.py` handler no longer imports or calls it.

## Tests authored

Added three test functions in `tests/test_paid_followup_uow.py`:
- owned task and ordered schedule events;
- missing consent, blocked fence and inactive subscription (parameterized);
- same-user fence lock requirement.

The parameterized denial test covers three denied-access states, giving five pytest cases across three new test functions.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
