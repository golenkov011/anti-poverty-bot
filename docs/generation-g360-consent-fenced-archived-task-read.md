# G360: consent-fenced archived task reads

Date: 2026-12-28

## Problem

The `/plan_archive` handler read archived task titles, dates and identifiers through the legacy `get_archived_open_tasks` storage function. The handler had a paid-access preflight and a final delivery check, but the actual data read was not part of the same USER_DATA transaction as current consent and entitlement validation.

## Change

- Added immutable `ArchivedTaskSnapshot` and `UserDataPaidFollowupCapability.get_archived_open_tasks`.
- SQLite adapter reuses the existing same-user Authorization Fence, exact privacy version and active/unexpired subscription checks in `_has_paid_access`.
- The query is scoped to the requesting user, returns only unfinished archived tasks, excludes tasks already carried forward, and preserves the existing order and bounded limit.
- Added `commercial_storage.get_archived_open_tasks_with_consent`.
- Migrated `/plan_archive` to the new wrapper. It keeps the paid-access preflight for user-facing guidance, while the UoW is authoritative and rechecks access inside the transaction. A final delivery gate remains immediately before both the empty-state and populated responses.
- Legacy `get_archived_open_tasks` remains defined for compatibility; the inspected `commercial.py` handler no longer imports or calls it.

## Tests authored

Added three test functions in `tests/test_paid_followup_uow.py`:
- archived task snapshot excludes carried-forward tasks and other users;
- missing consent, blocked fence and inactive subscription (parameterized);
- same-user fence lock is required.

The parameterized denial test covers three denied-access states, giving five pytest cases across three new test functions.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
