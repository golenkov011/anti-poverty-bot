# G143 — Invoice Delivery Uncertainty and First-Payment Recovery Patch Specification

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Parent finding:** G142-F01  
**Status:** exact implementation proposal only; no source/test/schema changes performed.

## 1. Objective

Prevent a confirmed Telegram Stars payment from becoming unrecoverable when invoice-link creation succeeded but the subsequent Telegram message delivery returned an uncertain error.

Preserve:
- no duplicate invoice or charge encouragement;
- no entitlement from unverified payment data;
- no automatic activation from a mere invoice-link creation;
- exact payment/event/intent identity;
- current paid-access duration and plan semantics;
- all legal sales gates.

## 2. Exact current failure chain

1. `_buy` reserves a `pending` payment intent.
2. One try block calls `create_invoice_link` and then `message.answer`.
3. Any exception calls `mark_payment_intent_failed(payload)`.
4. A message-delivery error after successful link creation can therefore turn a still-usable invoice intent into `failed`.
5. If that invoice is later paid, `successful_payment` records the event but `activate_subscription` rejects the `failed` first-payment intent.
6. `record_confirmed_payment_for_review` may persist a paid ledger row but does not change a failed intent to paid.
7. `_first_payment_recovery_mode` accepts missing-payment mode only for pending/checkout/expired intent, and existing-payment mode only when the intent is already paid.
8. The admin recovery function therefore cannot recover this exact state.

## 3. Proposed minimal source delta

### A. `commercial.py::_buy`

Split the current combined try block into two stages.

**Invoice creation stage**
- Call `create_invoice_link` in its own try.
- Only if this call raises before returning a URL, call `mark_payment_intent_failed(payload)`.
- Preserve current safe failure response and sanitized logging.

**Invoice delivery stage**
- Call `message.answer` in a separate try.
- If message delivery raises after a URL has been created:
  - do not mark the intent failed;
  - leave it pending, allowing the existing 30-minute expiry and delayed-confirmation logic to work;
  - tell the user that delivery status is uncertain, not to make another payment, and to contact `/paysupport` if no invoice message is visible.
- Do not expose the invoice URL in logs.
- Do not create a second invoice automatically.

This minimal change avoids a new schema state. It may temporarily leave an unused pending invoice until the existing expiry window, which is preferable to making a possibly paid invoice unrecoverable.

### B. `commercial_storage.py::_first_payment_recovery_mode`

Add one narrowly scoped recovery mode for an exact, already-recorded paid payment paired with a `failed` intent:
- name: `existing_payment_record_failed_intent`;
- all current exact checks remain mandatory: review status, XTR, first recurring flags, expiry, full Telegram event identity, exact intent owner/plan/currency/amount, exact paid payment user/payload/currency/amount/plan;
- additionally require the event's full immutable identity to equal the review row (already checked) and the payment row to equal the exact review/intent identity;
- do not permit a missing-payment record with failed intent;
- do not permit a failed intent to be changed to paid merely because an event exists.

### C. `commercial_storage.py::recover_confirmed_first_payment`

For the new mode only:
- keep the existing user lock and exact re-read after lock;
- require the exact admin confirmation in processing state;
- do not insert a second payment row;
- conditionally change the intent from `failed` to `paid` only after all payment/event/review/intent evidence is revalidated under lock;
- require rowcount 1;
- commit that intent transition atomically with subscription, chain, review, inbox and confirmation updates;
- rollback all writes if any exact rowcount/evidence check fails.
- Keep existing modes unchanged.

The intent transition is an administrative recovery decision based on an already-confirmed Telegram charge and exact paid ledger record; it is not an entitlement shortcut.

## 4. Tests to author (not execute)

Add focused tests for:
1. invoice-link creation failure marks intent failed;
2. invoice-link creation succeeds but message send fails — intent remains pending;
3. successful invoice delivery leaves intent pending until pre-checkout;
4. failed intent with no payment row is not recoverable;
5. failed intent with exact paid payment/event/review/intent evidence is eligible for the new mode;
6. mismatched user, payload, plan, currency, amount, status, event metadata or expiry is rejected;
7. recovery changes failed intent to paid in the same transaction as entitlement and review/inbox resolution;
8. injected failure after intent update rolls back intent, subscription, chain, review, event and confirmation;
9. repeated recovery cannot grant access twice;
10. another active/auto-renewing subscription still blocks recovery;
11. expired Telegram subscription period remains unrecoverable;
12. SQLite/PostgreSQL parity contract is covered when adapters are available.

No test is to be run without separate approval.

## 5. Exact files and functions in scope

- `commercial.py`: only `_buy`.
- `commercial_storage.py`: only `_first_payment_recovery_mode` and `recover_confirmed_first_payment`.
- `tests/test_payment_event_finalization.py`: add focused tests only if this remains the selected test module; otherwise request approval for a new dedicated test file.

No other functions or files are authorized by this proposal.

## 6. Exclusions

This proposal does not include:
- checkout CAS hardening (G142-F02);
- input validation at payment intent creation (G142-F03);
- new DB columns/tables or migration;
- changes to plan prices, payment period, terms, privacy, refund policy or sales switches;
- changes to payment providers or Telegram API calls;
- tests execution, compile, Actions, Neon/DB, production, deployment, merge or PR workflow changes.

## 7. Approval requested

Before implementation, owner approval must explicitly authorize the exact files/functions in section 5 and the described behavior. Approval of this design document alone does not authorize implementation. Test execution remains a separate approval gate.

## 8. Acceptance status

Design complete; implementation not started; tests not authored under this proposal; no runtime evidence. G142-F01 remains open until the approved patch is implemented and its tests are run successfully.
