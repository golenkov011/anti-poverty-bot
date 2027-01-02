# G441 — recurring consent implementation gap and release gates

Date: 2026-12-29  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Base HEAD: `48c773bf799cc715d98d2442c0b7522fbad22dd9`  
Type: source-only implementation review; no runtime, DB, Telegram, CI, merge or deployment actions.

## 1. Current implementation state

Since G439, the branch contains the G440 contract and a source implementation slice for explicit recurring-billing consent.

Implemented in source:
- `commercial.py` renders a tariff-specific recurring disclosure using the configured XTR price and the existing 30-day subscription period.
- A dedicated callback is required before invoice intent reservation. The callback checks private-chat ownership, disclosure version, current price and exact message text.
- The accepted disclosure hash, UTC timestamp and callback action ID are attached to the exact payment intent.
- Pre-checkout independently checks the exact user, plan, amount, XTR currency, period, disclosure version and disclosure hash before claiming the intent.
- `payment_intent_service.py`, `transaction_uow.py` and `sqlite_payment_capabilities.py` carry the evidence through the existing PaymentIntent capability.
- First-payment settlement requires valid consent evidence and transfers it to the retained payment row in the same settlement transaction.
- Renewal settlement requires consent evidence on the original first payment; it does not mint a new consent.
- Provider `active` subscription updates require consent on the exact original paid payment. Missing evidence is routed to review rather than enabling renewal.
- Confirmed payment review preserves exact valid evidence when available, but does not grant entitlement.

The current implementation is a draft source change, not a verified release.

## 2. Critical uncovered recovery path

The administrative recovery path remains outside the new consent/fence enforcement:

- `claim_payment_recovery_confirmation(charge_id, admin_id, auto_renew)` accepts the operator's boolean choice and persists it.
- `recover_confirmed_first_payment()` re-reads the confirmation and uses that boolean when writing `subscriptions.auto_renew` and `telegram_subscription_chains.auto_renew`.
- `recover_confirmed_renewal_payment()` follows the same operator-choice pattern.
- These legacy functions do not verify the new recurring-consent evidence on the exact original payment.
- They do not perform the G434 Authorization Fence → payment lock → confirmation/evidence → mutation sequence in one UoW.
- The handlers still expose `enabled|disabled` as an operator choice.

Existing tests in `tests/test_commercial_storage.py` explicitly exercise successful recovery with `auto_renew=True`. These tests have not yet been revised to enforce the new consent and lifecycle rules.

**Consequence:** the new purchase and provider-update gates do not close every path that can restore `auto_renew=1`. The implementation must not be described as complete while this legacy recovery path remains reachable.

The safe eventual design is the approved G434 fenced recovery capability, with exact consent evidence checked in the same transaction. The G433/G434 recovery implementation is not yet owner-approved. Until that separate scope is approved and implemented, no recovery path may be allowed to enable auto-renew merely from an administrator's observation or selection. Do not patch around the missing fence with a separate non-atomic read.

## 3. Retention and legal-review boundary

The current source diff adds consent evidence columns to both `payment_intents` and `payments`, and extends `init_commercial_db()` to add these columns to existing databases.

This is technically understandable because:
- unpaid intents are currently product data and may be erased by lifecycle cleanup;
- the payment ledger is retained for payment/accounting evidence;
- renewals need to correlate to the original paid order's consent evidence.

However, G440 explicitly left the lawful purpose, access restrictions and retention period for retained consent evidence unresolved. The user approved the distinct affirmative consent step, not a legal retention schedule or final disclosure wording.

Therefore:
- these source-level schema changes must not be deployed or applied to any database yet;
- no Neon inspection, DDL, migration execution or runtime startup is authorized by this review;
- legal/product review must approve the exact disclosure and the purpose, access policy and retention period for the minimum retained evidence;
- existing active subscriptions without retained consent require a separate transition policy; do not silently grandfather them.

## 4. Test coverage and missing gates

Source tests now cover:
- invoice disclosure appears before reservation;
- valid callback acceptance and stale-price rejection;
- missing and changed consent rejection at pre-checkout;
- malformed consent rejection at intent reservation;
- first payment without consent routed to review;
- renewal without original retained consent routed to review;
- provider `active` update without consent routed to review.

Still missing or incomplete:
1. Recovery with `enabled` is rejected unless exact consent and the approved fence-bound recovery path both pass.
2. First-payment and renewal recovery racing with `PRIVACY_REVOKE` and `ACCOUNT_CLOSE`.
3. Recovery confirmation prepared before a lifecycle fence transition cannot be claimed/executed afterward.
4. Existing active subscriptions with no consent cannot be silently treated as consented for future renewals.
5. Foreign-chat, malformed callback, duplicate/replayed callback and storage-failure callback cases.
6. Consent evidence transfer through every manual-review/reconciliation path, including exact identity and rollback.
7. Additive migration test verifies all new columns and preserves legacy rows without manufacturing consent.
8. PostgreSQL adapter parity. Current G386/G389 findings remain: payment/subscription service managers are SQLite-only, PostgreSQL capability adapters are missing, and production PostgreSQL runtime must fail closed.

The focused test files have been updated in source, but **no tests were executed**. GitHub Actions quota remains unavailable before its expected reset; re-check the actual quota after 2027-01-01. No test result is inferred from source inspection.

## 5. Required sequence before calling this feature complete

1. Approve the exact user-facing disclosure wording after legal/product review.
2. Decide the minimum retained consent evidence purpose, access policy and retention period.
3. Obtain separate owner approval for the G433/G434 fenced recovery implementation.
4. Add failing tests for the remaining callback, recovery, lifecycle-race, migration and settlement cases.
5. Implement recovery through the existing fence-first/payment-lock UoW; do not use a non-atomic legacy guard.
6. Complete PostgreSQL payment/subscription adapter parity or keep production PostgreSQL payment runtime disabled.
7. Run focused consent/payment/recovery tests, then the full suite, on the exact candidate SHA after the test environment is available.
8. Perform code review and adversarial race review on the verified candidate.
9. Request separate approval before any DB migration, payment enablement, Telegram live validation, merge or deployment.

## 6. Explicit non-actions

- No production or test database was opened or modified.
- No SQL/DDL or migration was executed.
- No Telegram API was called.
- No tests or GitHub Actions were run.
- No payment flags, secrets, Neon settings, Infrlo settings or deployment were changed.
- No PR was opened and no merge was performed.

## 7. Source references

- G433 admin payment surfaces lifecycle inventory.
- G434 payment recovery Authorization Fence race contract.
- G435 recovery fence test-gap inventory.
- G436–G439 provider state versus recurring-consent decisions.
- G440 recurring consent implementation contract and retention gate.
- `commercial.py`
- `commercial_storage.py`
- `payment_intent_service.py`
- `transaction_uow.py`
- `sqlite_payment_capabilities.py`
- `tests/test_payment_intent_service.py`
- `tests/test_payment_confirmation_service.py`
- `tests/test_subscription_update_service.py`
- `tests/test_commercial_storage.py`
