# G366: consent-fenced last-result restoration

Date: 2026-12-28

## Problem

The `/last_result` handler restored a completed diagnostic by calling legacy `get_user` and `list_tasks` reads after a separate privacy-consent preflight. The profile and active task content were therefore read outside the same transaction that verified the current Authorization Fence and privacy acceptance.

## Change

- Added immutable `DiagnosticProfileSnapshot`.
- Added `UserDataDiagnosticProgressCapability.get_completed_profile`.
- SQLite adapter requires the caller-owned USER_DATA transaction and same-user fence lock, verifies the exact current privacy version and an unblocked fence, and returns only a row whose `current_step='complete'`.
- Migrated `/last_result` to read current consent, completed profile and active task snapshots inside one USER_DATA UoW.
- The handler performs a final consent/fence delivery authorization before sending the report.
- Removed `get_user` and `list_tasks` imports and calls from `bot.py`; legacy storage functions remain available for compatibility elsewhere.
- Report calculations and user-visible output retain the existing fields and wording.

## Tests authored

Added four test functions in `tests/test_diagnostic_progress_uow.py`:
- completed profile and active task list are read under one consent-fenced UoW;
- missing consent and blocked fence deny profile/task reads (parameterized);
- profile access requires the same-user fence lock first;
- incomplete diagnostic answers are not exposed as a completed profile.

The parameterized denial test covers two denied states, giving five pytest cases across four new test functions.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
