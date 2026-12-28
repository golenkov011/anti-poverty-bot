# G367: consent-fenced financial context reads for AI and paid-plan creation

Date: 2026-12-28

## Problem

Two active paths loaded the completed financial profile through legacy `storage.get_user`:
- `/ask` loaded the profile before its AI request reservation and provider-dispatch checks;
- premium-plan creation after a successful payment loaded the profile after a separate privacy-consent preflight.

The later AI reservation and paid-plan creation had their own authorization checks, but the profile read itself was not inside the same USER_DATA transaction as the relevant consent/entitlement checks.

## Change

### AI context

- `/ask` now opens one USER_DATA UoW and locks the same-user Authorization Fence.
- It checks current privacy consent, separate AI consent and active paid entitlement in that transaction.
- It reads the completed diagnostic profile only if all three checks succeed.
- It derives the tariff quota from the paid progress snapshot returned by the same transaction, rather than a separate subscription read.
- The existing later AI reservation, immediate pre-dispatch check, provider settlement and answer-delivery gate remain in place as independent authoritative fences.
- No financial profile is read for an AI request when AI consent is absent.

### Premium plan creation

- `_ensure_premium_plan_for_payment` now reads the completed profile through the consent-fenced USER_DATA UoW.
- The downstream premium-plan creation path retains its exact charge proof, current consent and active Authorization Fence checks in its own transaction.
- Removed the remaining `storage.get_user` import and calls from `commercial.py`.

## Tests authored

Added two test functions in `tests/test_paid_followup_uow.py`:
- AI profile context is read only when privacy consent, separate AI consent and active paid access are all present in one UoW;
- without separate AI consent, paid context and profile are not read.

The completed-profile adapter's own tests remain in `tests/test_diagnostic_progress_uow.py`.

## Boundaries and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- PostgreSQL USER_DATA remains fail-closed until its adapter is implemented.
- Tests are authored but not executed; no test/build/lint result is claimed.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
