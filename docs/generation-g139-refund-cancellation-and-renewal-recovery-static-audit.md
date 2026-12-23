# G139 — Refund, Auto-Renew Cancellation, and Renewal Recovery Static Audit

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review type:** read-only source inspection  
**Status:** findings documented; no source or test files changed; no runtime validation performed.

## 1. Scope and inspected source

Inspected the current branch versions of:
- `commercial_storage.py` — payment refund reservation/finalization, subscription auto-renew synchronization, first-payment and renewal recovery, chain cancellation.
- `commercial.py` — `/refund`, `/cancel_subscription`, renewal-recovery and chain-cancellation operator handlers.

This is a static review only. No tests, compile, GitHub Actions, database/Neon, Telegram API, production, deployment, merge, or PR workflow operation was performed.

## 2. Positive controls observed

1. Refunds are restricted to exact local charge/user identity; orphan Stars payments are accepted only after an exact incoming invoice transaction is found in Telegram history and are recorded as `unmatched` refund-only ledger rows.
2. A refund is locally reserved as `refund_pending` before the Telegram refund API call.
3. A retry in `refund_pending` checks Telegram's outgoing Stars transaction history before sending another refund request.
4. Finalization requires `refund_pending` and is serialized by the per-user payment lock.
5. Refunding an older charge cancels entitlement only when that charge equals `subscriptions.last_payment_charge_id`; a later paid entitlement is not cancelled by this update.
6. Refund finalization resolves the exact charge's review/inbox rows and flags the associated subscription chain `review_required`; it does not guess whether Telegram auto-renewal is disabled.
7. User cancellation reads the subscription before calling Telegram, sends the exact original Telegram charge ID, and synchronizes the local subscription and chain under the per-user lock.
8. First-payment and renewal recovery re-read evidence under the user lock, verify Telegram event/payment/intent/review identity and expiry, prevent a competing active subscription, and commit entitlement, chain, review, inbox and confirmation changes together.
9. Recovery requires a separate administrator confirmation of the observed Telegram auto-renew state; recovery itself does not call Telegram or initiate a charge.

## 3. Findings

### G139-F01 — Refund operation has no exclusive processing claim after `refund_pending`
**Severity: MEDIUM (concurrency / operational ambiguity)**

`mark_payment_refund_pending(charge_id)` serializes the state transition and accepts an already-`refund_pending` row as a valid retry, but it does not return a distinct lease/claim to one handler. Two concurrent `/refund` handlers can both observe `refund_pending`, both query Telegram history before either refund is visible, and both proceed to `refund_star_payment`.

Telegram is expected to reject a second refund for the same charge, so this does not establish a duplicate payout. However, the application has no single-owner claim for the external side effect, and both handlers can race through an uncertain API response/reconciliation path.

**Required follow-up:** design a durable refund operation claim/lease with owner token and compare-and-set transitions, or an equivalent serialization protocol that is held across the external call without holding a database transaction open. Include crash recovery and stale-claim behavior. This is outside the already approved payment-finalizer patches and requires separate approval before source changes.

### G139-F02 — Telegram auto-renew cancellation precedes durable refund reservation
**Severity: MEDIUM (multi-step saga / recoverability)**

For a paid charge that backs the current active subscription and has auto-renew enabled, `/refund` first calls Telegram to cancel auto-renewal, then synchronizes local subscription/chain state, and only afterwards calls `mark_payment_refund_pending`.

If the final reservation fails after Telegram cancellation and local synchronization have succeeded, the refund itself is not called, but the independent auto-renew cancellation has already taken effect. The user-facing response says the refund did not start, but the combined operation has no durable parent operation record that represents the partially completed refund workflow.

This ordering avoids calling Telegram refund without a durable `refund_pending` reservation, but leaves the earlier external cancellation as a separate completed side effect.

**Required follow-up:** model refund + optional auto-renew cancellation as an explicit saga with durable stages, exact charge identity, and a recoverable operator/user status. Do not reverse a confirmed cancellation automatically. Requires separate approval.

### G139-F03 — Refund reconciliation treats a matching outgoing transaction as sufficient confirmation
**Severity: LOW / MEDIUM (evidence-strength review)**

`_telegram_refund_confirmed` searches the paginated Telegram Stars transaction history and confirms a refund when the transaction ID matches the requested charge and the receiver is the expected user. It does not additionally compare amount, currency, transaction type, or a refund-specific source discriminator in the returned transaction object.

The exact transaction ID plus receiver identity is a useful strong key, but the evidence contract should be checked against the exact Telegram Bot API transaction schema and representative history responses before treating it as final runtime proof.

**Required follow-up:** verify the current Telegram API object fields and determine whether amount/currency/type checks are available and required. This is a static contract question; no live Telegram query was made.

### G139-F04 — Chain-cancellation confirmation lifecycle deletes its processing receipt
**Severity: LOW / MEDIUM (auditability)**

`finish_chain_cancel_confirmation` deletes the exact `processing` confirmation after the operator reconciles cancellation. The active chain remains the durable business state, but the confirmation workflow itself leaves no completed record in this table. This limits post-incident reconstruction of who confirmed the uncertain cancellation and when.

**Required follow-up:** decide whether an append-only/minimal completion receipt is required by the operational audit and retention policy. Do not add retention periods or new tables without owner/legal approval.

## 4. Important boundaries and non-findings

- `mark_payment_refunded` updates subscription status only when the refunded charge equals the latest entitlement charge; this is an intentional protection for later paid periods.
- A refund does not itself prove that auto-renewal is disabled. The chain is marked `review_required` rather than silently declaring it disabled.
- A pending refund is reconciled against Telegram history before another refund call; the application does not intentionally issue a second refund after it has found the outgoing refund transaction.
- The static review does not prove Telegram API behavior, SQLite/PostgreSQL concurrency behavior, crash recovery, or real payment correctness.
- No finding here authorizes changing source, tests, schema, database, Telegram, production, CI, deployment, merge, or PR workflow.

## 5. Proposed next work

1. Build a narrow refund-operation state/lease specification and concurrency/failure matrix for G139-F01/F02.
2. Verify the Telegram transaction schema for G139-F03 against current official API documentation before proposing any code check.
3. Add G139-F04 to the retention/operational receipt decision register; no implementation until owner/legal sign-off.
4. Only after a separate, exact approval, prepare source changes and tests. Test execution remains separately gated.

## 6. Release evidence status

**Static review completed; runtime verification not performed.**  
The refund, cancellation, and recovery paths are not certified as concurrency-safe or production-ready by this document. The previously authored payment-finalizer tests remain unexecuted.
