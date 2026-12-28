# G364: paid-entitlement gate for reminder delivery

Date: 2026-12-28

## Problem

The reminder worker performed separate legacy privacy-consent and subscription reads, then used the privacy-only delivery gate immediately before Telegram send. Subscription expiry could race with those earlier reads, allowing a paid reminder to pass a final check that did not itself verify paid entitlement.

## Change

- Added `UserDataPaidFollowupCapability.authorize_paid_followup_delivery`.
- SQLite implementation delegates to the shared authoritative paid-access check, requiring the caller-owned USER_DATA transaction, same-user Authorization Fence first, exact current privacy version, unblocked fence and active unexpired subscription.
- Added `commercial_storage.authorize_paid_followup_delivery`.
- Both daily and task reminder workers now use the paid-access gate before reading reminder due-state and before their Telegram send. Removed the separate legacy consent/subscription preflight reads from these worker paths; the UoW is authoritative.
- If the gate denies access, reminder settings are disabled and no reminder message is sent. If the gate encounters a database error, the worker fails closed and skips the send without changing reminder settings.

## Tests authored

Added three test functions in `tests/test_paid_followup_uow.py`:
- authorized paid reminder delivery;
- missing consent, blocked fence and expired subscription (parameterized);
- same-user fence lock requirement.

The parameterized denial test covers three denied-access states, giving five pytest cases across three new test functions.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- The pre-send gate still cannot make a Telegram network send atomic with a later consent/entitlement revoke. Durable reminder claim/lease and unknown-send reconciliation remain separate G349 work; no exactly-once guarantee is claimed.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
