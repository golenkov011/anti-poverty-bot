# G359: consent-fenced active plan task reads

Date: 2026-12-28

## Problem

The `/plan` handler read active task titles, due dates and statuses through the legacy `list_tasks` function, then checked consent only before sending the result. The response gate prevented disclosure after a revoke, but the data read itself was outside the purpose-bound USER_DATA transaction.

## Change

- Added immutable `UserTaskSnapshot` and `UserDataPrivacyConsentCapability.get_active_tasks`.
- SQLite implementation requires the caller-owned USER_DATA transaction, the same user's Authorization Fence lock, an unblocked fence and the exact current privacy notice version before reading active tasks.
- The query is scoped by `user_id`, returns only open/done tasks, and preserves due-date/creation ordering.
- Added `commercial_storage.get_tasks_with_consent` as the application wrapper.
- Migrated `/plan` from legacy `list_tasks` to the new snapshot. The handler retains the separate final delivery authorization check immediately before either the empty-plan response or task-list response.
- The legacy `list_tasks` function remains for compatibility; the inspected `commercial.py` handler no longer imports or calls it.

## Tests authored

Added four test functions in `tests/test_diagnostic_progress_uow.py`:
- immutable task snapshot and stable ordering;
- user isolation;
- missing consent and blocked fence (parameterized);
- same-user fence lock requirement;
- stale privacy version.

The parameterized denial test yields five pytest cases across four new test functions.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
