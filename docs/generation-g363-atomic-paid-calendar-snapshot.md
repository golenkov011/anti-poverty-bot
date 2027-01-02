# G363: atomic paid calendar rebalance and snapshot

Date: 2026-12-28

## Problem

After G358, `/calendar` performed adaptive rebalancing inside USER_DATA, committed, then loaded task rows through the legacy `get_plan_calendar` function in a separate transaction. The response gate prevented disclosure after a revoke, but the read itself was not inside the same paid-access/consent transaction as the rebalancing.

## Change

- Added `UserDataPaidFollowupCapability.get_plan_calendar`, returning immutable `UserTaskSnapshot` values only when the same-user fence, exact privacy version and active paid entitlement are valid.
- SQLite implementation requires the caller-owned transaction and reuses the same paid-access guard as other paid follow-up operations.
- Migrated `/calendar` so it performs both adaptive rebalancing and the active-calendar read inside the same USER_DATA UoW and transaction.
- The handler performs a final delivery authorization check before both empty and populated responses.
- Removed the legacy `get_plan_calendar` import/call from the inspected `commercial.py` handler. The storage function remains for compatibility.

## Tests authored

Added two test functions in `tests/test_paid_followup_uow.py`:
- rebalancing and calendar snapshot share one authorized UoW, returning the adjusted task date;
- missing consent, blocked fence and inactive subscription (parameterized).

The parameterized denial test covers three denied-access states, giving four pytest cases across two new test functions.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
