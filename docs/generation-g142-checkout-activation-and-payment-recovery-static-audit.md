# G142 — Checkout, Payment Activation, and Recovery Static Audit

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review type:** read-only source inspection  
**Status:** findings documented; no source or test files changed; no runtime validation performed.

## 1. Scope

Inspected:
- `commercial_storage.py`: payment intent creation, pre-checkout claim, subscription activation, confirmed-payment review, Telegram event inbox, first-payment recovery classification.
- `commercial.py`: invoice purchase flow, pre-checkout validation, successful-payment handler.
- `tests/test_payment_event_finalization.py`: current payment finalizer and reconciliation tests.

No tests, compile, GitHub Actions, database/Neon, Telegram API, production, deployment, merge, or PR workflow operation was performed.

## 2. Positive controls observed

1. Checkout creation serializes per user with `payment_user_locks`; only one pending/checkout invoice is allowed.
2. Pre-checkout validates exact Telegram user, XTR currency, amount, known plan, invoice age, legal-sales switches and accepted terms.
3. Checkout claim uses the exact query ID for idempotent repeated pre-checkout delivery and blocks a different query while the lease is live.
4. Successful-payment event is durably inserted before entitlement logic; charge ID is a unique idempotency key and conflicting event data is rejected.
5. Activation serializes per user, rejects an existing charge ID, verifies exact intent/user/plan/currency/amount, and writes payment, intent status, subscription entitlement and chain in one transaction.
6. Renewal activation verifies original and latest paid charges, subscription expiry extension, chain identity and state; the user lock serializes renewal with cancellation/refund.
7. Activation failure is not reported as success. The handler attempts to preserve the confirmed charge in the review ledger and directs the user not to pay again.
8. The review ledger does not itself grant access. Recovery requires exact event, intent, payment and administrator confirmation evidence.
9. The admin recovery classification is deliberately strict about event identity and paid-payment evidence.

## 3. Finding G142-F01 — Invoice-link delivery failure can strand a real first payment

**Severity: MEDIUM (recoverability / support operations)**

In `commercial.py::_buy`, the same try block covers:
1. `create_invoice_link(...)`, and
2. sending the resulting URL to the user with `message.answer(...)`.

If invoice-link creation succeeds but the message-send call raises after an uncertain delivery result, the exception handler calls `mark_payment_intent_failed(payload)`. That helper changes a still-`pending` intent to `failed`.

If the user nevertheless received the invoice URL and later completes payment, `successful_payment` durably records the Telegram event, but `activate_subscription` rejects a first payment whose intent is `failed` (it accepts only pending/expired/checkout). The handler then records the paid transaction for manual review.

The review recorder can insert the exact paid payment row for a matching intent, but it does not change a `failed` intent to `paid`. The first-payment recovery classifier has two accepted modes:
- missing payment record with intent status pending/checkout/expired; or
- existing paid payment record with intent status paid.

Therefore, the combination `payment.status=paid + intent.status=failed` does not match either recovery mode. A confirmed, correctly matching Telegram payment can become permanently ineligible for the existing automatic admin recovery path, even though its payment event and review row are present.

This is not evidence that such a payment has occurred; it is a reachable state based on the current exception boundary and state predicates.

**Recommended correction for a separately approved patch:**
- Split invoice-link creation from message delivery.
- Mark the intent failed only when invoice-link creation itself definitively failed before a usable invoice was created.
- If link delivery is uncertain after invoice creation, retain a recoverable invoice state (or a distinct delivery-unknown state) and block duplicate invoice creation until reconciled.
- Add an explicit recovery classification for a paid, exact-matching payment attached to a failed/delivery-unknown intent, with strong evidence and no automatic entitlement unless the exact Telegram invoice and payment identity are verified.
- Keep the existing fail-closed behavior for mismatched identity.

## 4. Finding G142-F02 — Checkout claim's conditional UPDATE is broader than its read predicate

**Severity: LOW / MEDIUM (defensive concurrency contract)**

`claim_payment_intent_for_checkout` reads and validates status, age, currency, amount, owner and existing checkout query under the per-user lock, but its final UPDATE predicate is only `WHERE payload=? AND user_id=?`. It does not repeat the expected status, checkout query ID, currency and amount in the mutation predicate, nor assert a specific previous status in SQL.

The current shared per-user lock serializes the known payment mutation paths, so the static review does not establish a present race in the supported code paths. However, the final write is not self-fencing if a future caller mutates the intent without the same lock, or if a new path is introduced.

**Recommended correction:** add expected prior status and exact checkout identity to the UPDATE predicate and require rowcount 1; keep the per-user lock as the primary serialization mechanism. Add stale-state and competing-query tests.

## 5. Finding G142-F03 — Payment intent creation lacks storage-boundary domain validation

**Severity: LOW (defence in depth)**

`create_payment_intent(user_id, plan, amount, payload)` persists the supplied plan and amount without enforcing positive user ID, allowed plan values, positive integer Stars amount, or a non-empty bounded payload. The current `_buy` caller selects plan and price from the server-side `PLANS` mapping and constructs the payload internally, so this is not directly user-controlled in the observed path.

**Recommended correction:** validate the domain invariants at the storage boundary, and add tests for invalid plan/amount/user/payload. Do not treat this as permission to alter the API or existing pricing.

## 6. Important boundaries and non-findings

- A duplicate `successful_payment` event with the same charge ID and identical immutable fields is idempotent; conflicting event identity is rejected.
- First-payment activation permits a delayed Telegram-confirmed payment after the local invoice TTL when the exact intent remains pending/expired/checkout. This is intentional and prevents a late webhook from stranding a confirmed charge.
- A second charge for an already-paid first invoice cannot reactivate it because the intent status is no longer payable.
- Refund and cancellation use the same per-user payment lock, protecting against entitlement changes during those local transactions.
- The current tests file focuses on event finalization and administrative reconciliation; no runtime test evidence was found for the checkout/activation/recovery scenarios in this review. This statement is limited to the inspected test file, not a complete repository-wide test inventory.
- No payment prices, tariffs, legal terms, or sales switches were changed.

## 7. Proposed next work

1. Prepare a narrow G142-F01 recovery-state patch proposal and exact tests.
2. Prepare G142-F02 expected-state CAS patch proposal.
3. Prepare G142-F03 input-validation patch proposal.
4. Before implementation, request separate approval specifying exact source files and functions. Tests may be authored only under the approved scope; test execution remains separately gated.

## 8. Release evidence status

**Static review completed; runtime verification not performed.**  
The checkout and activation paths are not certified by this document as runtime-safe, race-free, or production-ready. No real payment was made or inspected.
