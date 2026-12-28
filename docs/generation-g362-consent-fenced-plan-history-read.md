# G362: consent-fenced plan history reads

Date: 2026-12-28

## Problem

The `/plan_history` handler read archived plan summaries and linked diagnostic metrics through the legacy `get_plan_history` function. Although the handler performed paid-access preflight and final delivery authorization, the query itself was outside the same USER_DATA transaction as current consent and subscription validation.

## Change

- Added immutable `PlanHistorySnapshot`.
- Added `UserDataPaidFollowupCapability.get_plan_history`.
- SQLite adapter checks the same user's Authorization Fence, exact current privacy version, open fence and active/unexpired subscription inside the caller-owned USER_DATA transaction.
- Reused the existing plan/revision/diagnostic-link query and ordering; all historical plan counts, revision metadata and linked diagnostic metrics are preserved in immutable snapshots.
- Added `commercial_storage.get_plan_history_with_consent`.
- Migrated `/plan_history` to the new wrapper. It keeps paid-access preflight for guidance, uses the UoW as the authoritative access check, and performs a final privacy-delivery check before both empty and populated responses.
- Legacy `get_plan_history` remains for compatibility; the inspected `commercial.py` handler no longer imports or calls it.

## Tests authored

Added three test functions in `tests/test_paid_followup_uow.py`:
- historical plan, revision and linked diagnostic metrics are returned;
- missing consent, blocked fence and inactive subscription (parameterized);
- same-user fence lock requirement.

The parameterized denial test covers three denied-access states, giving five pytest cases across three new test functions.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
