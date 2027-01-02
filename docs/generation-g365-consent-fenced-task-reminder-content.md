# G365: consent-fenced task reminder content retrieval

Date: 2026-12-28

## Problem

The reminder worker previously loaded task titles and due dates from `get_due_task_reminders` before checking the user's current privacy consent and paid entitlement. A later send gate could prevent delivery, but the sensitive task content had already been read outside USER_DATA.

## Change

- Added `TaskReminderDeliverySnapshot` and `UserDataPaidFollowupCapability.get_task_reminder_delivery_snapshot`.
- SQLite implementation verifies the same-user Authorization Fence, current privacy version, open fence and active/unexpired subscription, then checks both reminder settings, task reminder due time and open task status before returning task title/date.
- Added `commercial_storage.get_task_reminder_delivery_snapshot` as the application wrapper.
- Added identifier-only `get_due_task_reminder_candidates`; it returns only user/task IDs for worker scheduling. The worker now fetches title and due date through the UoW only after the access gate.
- The worker no longer calls the legacy `is_task_reminder_due` read. The legacy `get_due_task_reminders` projection remains available for compatibility but is not used by the active worker.

## Tests authored

Added three test functions in `tests/test_paid_followup_uow.py`:
- task title/date are returned for a due reminder with valid consent and paid entitlement;
- missing consent, blocked fence, expired subscription, disabled reminder and completed task (parameterized);
- same-user fence lock requirement.

The parameterized denial test covers five denied/not-due states, giving seven pytest cases across three new test functions.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- The identifier-only candidate query is still a scheduling scan; it does not claim a durable lease or exactly-once delivery. G349 claim/lease and unknown-send reconciliation remain open.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
