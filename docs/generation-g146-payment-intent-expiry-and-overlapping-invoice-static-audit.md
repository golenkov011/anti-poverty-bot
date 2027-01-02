# G146 — Payment Intent Expiry and Overlapping Invoice Static Audit

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review type:** read-only static analysis  
**Status:** no new confirmed overlapping-invoice defect found in the reviewed paths; important invariants and test gaps documented.

## 1. Scope and source snapshot

Reviewed current branch versions:

- `commercial_storage.py` — `create_payment_intent`, `claim_payment_intent_for_checkout`, `activate_subscription`, `_first_payment_recovery_mode`, `has_unresolved_payment_activity`, `record_telegram_payment_event`.
- `commercial.py` — `_buy`, pre-checkout validation, `successful_payment`, `/paysupport`.

Source blob at review:
- `commercial_storage.py`: `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a`
- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`

No tests, compilation, Telegram API calls, database access, Actions, deployment, merge or production changes were performed.

## 2. Positive controls observed

### 2.1 Intent expiry and checkout lease

- Pending intents are expired after 30 minutes.
- Checkout claims are expired after 10 minutes.
- Pre-checkout independently checks invoice age and rejects invoices older than 30 minutes.
- First-payment activation accepts an authoritative successful Telegram payment for a locally expired intent, because pre-checkout already approved the payment and webhook delivery may be delayed.
- Recovery mode accepts an expired intent only when the exact Telegram-confirmed payment/event/review evidence satisfies the recovery contract.

### 2.2 Overlapping invoice protection

A stale checkout can become locally `expired` after 10 minutes while its invoice URL may still be within the 30-minute pre-checkout age window. This is not, by itself, proof that two invoices can be paid:

- a new intent is created under the per-user payment lock;
- pre-checkout of a candidate invoice checks for another live `pending` or `checkout` intent;
- therefore, while a newer intent is live, an older expired invoice cannot claim checkout;
- after the newer intent is definitively failed or expired, an older invoice may be eligible again only if it remains within the 30-minute age bound and passes all identity/entitlement checks.

This is a subtle but meaningful invariant. It depends on both the per-user lock and the cross-intent live-state check; changing either independently could create a double-invoice acceptance window.

### 2.3 Payment confirmation and expiry

The payment activation path does not reject a genuine Telegram-confirmed first payment merely because the local pending intent aged out after pre-checkout. This avoids stranding a paid user when Telegram's successful-payment update is delayed. Activation still requires exact user, payload, plan, currency, amount and a payable intent state, and records the payment under the per-user lock.

## 3. No new confirmed defect in reviewed expiry path

Static review did not establish a path where two distinct invoices for the same user can both pass pre-checkout concurrently, assuming all relevant payment-intent mutations continue to use the same per-user lock and the current live-intent check remains intact.

This is a static conclusion only, not a concurrency test result.

## 4. Test coverage gaps — recommended additions

The reviewed code relies on cross-function invariants that should be covered explicitly:

1. Old checkout reaches the 10-minute claim expiry; a new invoice intent is created; old invoice pre-checkout is rejected while new intent is pending.
2. New invoice is definitively rejected and its intent becomes failed; an older still-age-valid invoice can be evaluated according to the existing policy without creating duplicate entitlement.
3. New invoice delivery is uncertain and its intent remains pending; old invoice pre-checkout is rejected.
4. Pending intent reaches 30 minutes; a new intent can be created; old invoice is rejected by the independent invoice-age check.
5. Telegram confirms a first payment after local intent expiry; exact successful-payment processing still activates once.
6. Two different invoice payloads race through pre-checkout; at most one claim succeeds.
7. Repeated same pre-checkout query remains idempotent.
8. Database failure during intent expiry or claim fails closed and does not approve pre-checkout.

These are proposed tests only; none were added or run in this audit.

## 5. Existing open issue remains separate

G142-F02 remains a documented medium-priority hardening item: the final checkout state update is keyed by payload and user but does not encode the expected prior state/query/currency/amount in its UPDATE predicate. The current per-user lock and prior validation are the main serialization controls. This audit does not change that finding or authorize its implementation.

## 6. G143/G145 interaction

G145's uncertain invoice-creation path leaves the new intent pending. That is important: the live-intent check blocks a competing older invoice from passing pre-checkout while the uncertain new intent remains unresolved. The user-facing warning not to create/pay another invoice is consistent with this state.

The intent will eventually age out under the existing 30-minute rule; a later invoice request is possible only after the normal expiry logic runs. This audit does not claim that a remote invoice URL can be revoked.

## 7. Release status

G143 and G145 source changes remain implemented but not runtime-verified. G146 is a static review only. The SQLite test approval remains limited to isolated SQLite tests; no Actions, production, live Telegram API, Neon database, deployment or merge was used.

Payment processing must not be described as fully verified or production-ready until the focused tests and required PostgreSQL/concurrency checks have passed and all release/legal/operational gates are approved.
