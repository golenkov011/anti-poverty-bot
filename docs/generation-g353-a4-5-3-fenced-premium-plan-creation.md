# Generation G353 — A4.5.3 fenced Premium plan creation

Date: 2026-12-28

## Scope

Move post-payment Premium plan creation from legacy `add_plan_tasks` into a transaction-bound capability. Preserve the existing charge-specific idempotency key and all plan replacement side effects.

## Implementation

- Added `PaymentSettlementCapability.create_premium_plan` contract.
- Implemented it in `SQLitePaymentSettlementCapability`.
- New payment service `create_premium_plan_for_payment` opens the existing fenced `FINALIZE` payment UoW and acquires locks in the established order:
  1. Authorization Fence;
  2. Payment scope;
  3. consent/payment/subscription revalidation and plan writes.
- The adapter fails closed unless all of the following hold in the same transaction:
  - fence is unblocked;
  - current privacy acceptance has the exact expected version;
  - exact `charge_id` belongs to the user and its payment is `premium/paid`;
  - the user's subscription is `active/premium` and `last_payment_charge_id` is exactly that charge.
- Preserved deterministic UUID5 plan ID derived from user and exact charge.
- Preserved idempotency conflict detection, previous plan snapshot, archiving of open/done tasks, disabling old reminders, creation of new tasks/reminders, and action-plan revision metadata.
- `commercial.py::_ensure_premium_plan_for_payment` now performs a consent preflight before reading the financial profile, computes the same 90-day schedule, then delegates the authoritative write to the fenced payment UoW.
- Both newly settled and duplicate Telegram payment paths continue to call the same idempotent plan-recovery helper.

## Tests authored

New file: `tests/test_premium_plan_settlement_capability.py`.

Five test functions cover thirteen pytest cases:
- exact successful replacement of the prior plan, reminders and revision;
- missing consent, blocked fence, unpaid/refunded payment, wrong plan, non-current charge and inactive or expired subscription;
- idempotent retry for exact charge/content;
- conflicting reuse of the charge-derived idempotency key and mismatched title/due-day lengths.

Tests have not been executed.

## Boundaries and limitations

- Source and tests only; no DDL, migration, PostgreSQL adapter, production DB, Telegram API, merge or deployment.
- The premium profile/diagnostic is read before the payment UoW, after a privacy-consent preflight. The write rechecks the exact current consent version and Authorization Fence, so a concurrent revoke blocks plan creation. A later full profile-read capability may remove this preflight/read separation.
- SQLite is the only supported adapter for this UoW. PostgreSQL remains fail-closed.
- GitHub Actions quota was previously exhausted through 2027-01-01; no Actions run was started.
- No pytest, lint, build or runtime verification was performed.

## Commits

- Regression tests: `cab6b433b200356529cf47d30800bb58058a4b0d`
- Contract: `a41167a2dab38e57925f67dc792d4eee581d97bc`
- SQLite adapter: `51c941b4f780855bb549d10cdc521a667f8fb898`
- Payment service: `dcd597008d470eb669025ff039346dd885425fd1`
- Runtime integration: `188047e641a5c1f7ae055391d2e5799769256d24`
- Precise idempotency test assertion: `6be09ee223e816fa34f76a8ffbd7c106db65484e`
- Expired subscription guard: `f861f0b9488ac1f2c0f4f52f2bae0c8230f2e3b5`
- Expired subscription regression: `ff8435d4682db0c59682250eee3b5c1c3e0eeaf6`
- Fresh SQLite session fixture: `f503fb6df0e57523b6ffc9dd15441f0a8a611a44`
