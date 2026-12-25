# G159 — Payment workflow to ExternalOperation integration map

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Scope: static mapping of current payment storage functions and Telegram handlers to the approved ExternalOperation P1 design. Documentation only.

## 1. Purpose and evidence

This document maps the existing payment flows to the future canonical ExternalOperation coordinator. It identifies which work is local database mutation, which work calls Telegram, where current transaction boundaries split, and where a future composed Payment + ExternalOperation UoW is required.

Reviewed current branch files:
- commercial_storage.py — payment intent, checkout, activation, payment inbox, subscription chain, cancellation, refund and reconciliation functions.
- commercial.py — successful_payment, user cancellation, admin chain cancellation, refund and admin reconciliation handlers.
- P0 contracts: external_operation.py, external_operation_repository.py, external_operation_coordinator.py, transaction_uow.py and readiness_contracts.py.

This is static source mapping. No source, schema, tests, Telegram calls, DB or production changes were made.

## 2. Current workflow map

### 2.1 Invoice creation and pre-checkout

Current local functions:
- create_payment_intent(user_id, plan, amount, payload)
- mark_payment_intent_failed(payload)
- get_payment_intent(payload)
- claim_payment_intent_for_checkout(payload, user_id, currency, amount, query_id)

Current Telegram boundaries are invoice-link creation and pre-checkout validation in commercial.py.

Observed:
- Intent creation commits before the Telegram invoice-link request.
- A definitive TelegramBadRequest can mark the intent failed.
- An uncertain invoice-link creation exception leaves the pending intent available for reconciliation rather than assuming the provider rejected it.
- Pre-checkout claims the exact intent under the per-user payment lock before accepting checkout.

P1 mapping:
- Keep the payment intent as the local business record.
- Decide explicitly whether invoice-link creation is represented as an ExternalOperation or remains an idempotent preparatory API call. Do not silently classify it as a refund/cancellation operation.
- If represented, prepare and persist the operation before Telegram request; only definitive provider rejection may close it as retryable/failed. Uncertain outcome must remain unresolved until checked.
- The pre-checkout claim itself is an inbound Telegram authorization event and should remain a local atomic payment-intent transition; it is not an outgoing provider operation.
- No payment activation occurs at invoice creation or pre-checkout.

### 2.2 Successful payment and entitlement activation

Current sequence in successful_payment:
1. Persist Telegram-confirmed payment event using record_telegram_payment_event.
2. Read and validate exact payment intent and Telegram metadata.
3. Activate payment + subscription + subscription chain using activate_subscription.
4. Mark inbox event processed using mark_telegram_payment_event_processed.
5. On mismatches/failure, preserve event/review state for manual reconciliation.

Observed:
- The event inbox is committed before entitlement logic.
- activate_subscription owns a separate transaction and payment-user lock; it inserts payment, updates intent, subscription and chain atomically within that function.
- Inbox finalization is a later transaction, with its own payment lock and exact entitlement verification.
- Therefore payment activation and inbox processed status are intentionally recoverable across a transaction boundary; they are not currently one atomic transaction.

P1 mapping:
- Preserve durable inbox-first behavior so a confirmed Telegram payment is never lost if later work fails.
- Implement activation as a connection-accepting Payment repository operation inside a PAYMENT UoW; do not call the existing activate_subscription wrapper from inside that UoW.
- The payment activation UoW must atomically write payment, intent, subscription and chain records.
- Inbox processed/review transition must use exact committed payment evidence and remain idempotent. Decide whether it joins the activation transaction or stays a separate recoverable finalization transaction; do not erase the existing recovery path.
- Inbound successful_payment itself does not require an outgoing refund/cancellation ExternalOperation. It is the authoritative inbound payment event.
- Do not let a generic ExternalOperation state grant entitlement; entitlement remains governed by exact payment and subscription records.

### 2.3 User subscription auto-renew cancellation

Current handler: cancel_subscription.
Current storage:
- get_subscription_for_cancellation / get_subscription — read-only
- mark_subscription_cancelled(user_id, telegram_charge_id) — local write under payment-user lock

Current order:
1. Read exact subscription.
2. Call Telegram edit_user_star_subscription with original charge ID.
3. On confirmed result, synchronize local subscription and chain.
4. Preserve paid access until existing expiry.

P1 mapping:
- Use operation_type = subscription_auto_renew_cancel (canonical name to be frozen before implementation).
- Identity must be stable for the exact provider effect and original subscription charge, with HMAC reference digest and approved key version.
- Prepare operation and persist CLAIMED/RUNNING boundary before Telegram call.
- Call Telegram outside transaction.
- On confirmed response, one PAYMENT FINALIZE UoW must update local subscription/chain and mark ExternalOperation SUCCEEDED with audit atomically.
- On uncertain response, transition to UNKNOWN; do not blindly call Telegram again.
- Reconcile against authoritative Telegram subscription state, then finalize only with verified evidence.
- Paid entitlement expiry must remain unchanged; disabling renewal is not immediate revocation.

### 2.4 Admin cancellation of a specific subscription chain

Current handler: admin_confirm_chain_cancellation.
Current storage:
- claim_chain_cancel_confirmation
- get_telegram_subscription_chain
- mark_telegram_subscription_chain_cancelled
- finish_chain_cancel_confirmation

Current order:
1. Claim exact one-time admin confirmation.
2. Read exact chain and check auto_renew.
3. Call Telegram cancellation for the chain's original charge.
4. Mark local chain cancelled and finish confirmation.
5. If Telegram outcome is uncertain, keep claim blocked for manual inspection.

P1 mapping:
- Use the same canonical subscription_auto_renew_cancel operation type and identity rules as user cancellation; the actor/admin confirmation is audit context, not a second logical provider operation.
- Admin confirmation record remains authorization evidence and must be checked before claim.
- The operation and admin confirmation claim must be coordinated without introducing a second provider call for the same canonical identity.
- On confirmed Telegram state, local chain update + operation success + audit must be one transaction.
- Preserve exact-chain scope. Other subscription chains and paid access are not changed.
- A stale/uncertain confirmation cannot be used to bypass UNKNOWN.

### 2.5 Refund

Current handler: admin_refund.
Current storage:
- get_payment_by_charge_id
- record_orphan_star_payment_for_refund (refund-only record creation after authoritative history lookup)
- mark_subscription_cancelled
- mark_payment_refund_pending
- mark_payment_refunded
- Telegram history scan / _telegram_refund_confirmed

Current order for an active linked auto-renew subscription:
1. Read exact payment and linked subscription.
2. Call Telegram auto-renew cancellation.
3. Synchronize local subscription/chain.
4. Mark payment refund_pending.
5. Query Telegram history if previous refund is pending.
6. Call Telegram refund_star_payment if history does not already confirm it.
7. Mark payment refunded and reconcile inbox/review records.
8. Notify user after local finalization.

Observed risk:
- For a paid payment linked to an active auto-renew subscription, the Telegram cancellation call currently occurs before durable refund_pending reservation.
- Cancellation and refund are two distinct provider effects and must not be collapsed into one ExternalOperation identity.
- A workflow_id is suitable to correlate them while preserving two operation IDs and two canonical identities.
- Telegram refund outcome can be uncertain; local refund_pending is already the safety barrier against blind repeat.

P1 mapping:
- Create one workflow_id for the refund workflow.
- Create a distinct cancellation operation if auto-renew cancellation is required, and a distinct refund operation for the exact refunded charge.
- Persist the refund workflow intent and both operation identities before the first external side effect, in one transaction where feasible.
- Execute cancellation first when required. Reconcile uncertain cancellation before proceeding.
- Only after cancellation state is confirmed and local state is synchronized may the refund operation be claimed and invoked.
- Persist refund-pending state and operation claim/RUNNING state before calling Telegram refund.
- Telegram refund call occurs outside transaction.
- On authoritative refund confirmation, one PAYMENT FINALIZE UoW marks payment refunded, resolves relevant inbox/review state, and marks refund operation SUCCEEDED with audit.
- If provider history is incomplete or inconclusive, leave refund operation UNKNOWN/NEEDS_REVIEW and do not issue a blind second refund.
- If refund concerns an older payment and a later subscription period is active, preserve the later entitlement exactly as current payment logic requires.
- For orphan payments, first persist the exact refund-only payment record from complete authoritative history; then prepare the refund operation. Do not grant subscription entitlement from an orphan record.

### 2.6 Payment event reconciliation and recovery

Current functions include:
- reconcile_payment_event_as_processed
- mark_telegram_payment_event_processed
- recover_confirmed_first_payment
- recover_confirmed_renewal_payment
- mark_payment_refund_pending / mark_payment_refunded
- admin payment and chain reconciliation handlers

P1 mapping:
- Read-only history scans and operator reports do not mutate ExternalOperation.
- A reconciliation that changes operation status must use RECONCILE purpose, trusted verifier-issued evidence and exact operation status/fence.
- A payment inbox event may be marked processed only after exact existing payment + entitlement evidence is re-read under payment lock.
- A refund history match must verify exact charge reference and authoritative refund outcome. Do not infer refund amount sign/representation; provider semantics remain a release gate.
- Recovery commands must not manufacture entitlement or bypass an existing UNKNOWN operation.
- Operator confirmation is authorization input, not provider evidence.

## 3. Required connection-accepting Payment repository surface

The future Payment capability needs a narrow connection-bound API, not direct calls to current top-level wrappers. Candidate methods to be finalized against actual callsites:

- lock_payment_scope(user_id)
- get_payment_intent(payload)
- claim_payment_intent_for_checkout(...)
- record_payment_event_if_absent(...)
- activate_first_payment(...)
- activate_renewal(...)
- get_payment_by_charge_id(...)
- reserve_refund(charge_id, workflow_id)
- finalize_refund(charge_id, verified_refund_evidence)
- sync_subscription_auto_renew(...)
- finalize_subscription_cancellation(...)
- resolve_payment_event_processed(...)
- resolve_payment_event_review(...)

This is a candidate interface list, not an approved source change. Methods must be separated into read/write capabilities and must not expose arbitrary SQL or raw connections.

All payment mutations and corresponding ExternalOperation state/audit writes must share the same UoW. Existing top-level functions that open get_db() and commit internally cannot be nested inside that UoW.

## 4. ExternalOperation identity and workflow rules

- Refund identity is bound to the exact refunded charge.
- Auto-renew cancellation identity is bound to the exact subscription chain's original charge, subject to authoritative verification of Telegram semantics.
- Refund and cancellation are separate operations, even when they share workflow_id.
- workflow_id is correlation metadata only and never a deduplication key.
- The actor/admin ID is not included raw in the canonical provider identity; use an approved pseudonymous audit reference.
- Fingerprints include only approved immutable fields. Do not add amount or currency until provider semantics and exact field meaning are verified.
- HMAC key rotation uses versioned aliases; no alias remapping.
- No operation is considered SUCCEEDED from an HTTP/API return alone if local exact identity and payment state do not match.

## 5. Lock and network boundaries

For all payment mutations:
1. Acquire payment_user_locks for the exact user.
2. Lock exact payment/intent/subscription/chain rows in one deterministic order.
3. Lock/update ExternalOperation state and aliases in the same UoW.
4. Append audit and required outbox records.
5. Commit once.

Telegram API calls and Telegram history pagination must occur outside database transactions. Before any call, durable operation state must exist. After any call, the result must be finalized or reconciled in a new UoW.

No payment flow acquires product generation locks.

## 6. P1 acceptance cases derived from current callsites

- PAY-EXT-01 First invoice operation timeout is not misclassified as definitive rejection.
- PAY-EXT-02 Duplicate successful_payment event does not create duplicate entitlement or operation.
- PAY-EXT-03 Payment activation and subscription chain write are atomic.
- PAY-EXT-04 Inbox processed state cannot precede exact committed entitlement.
- PAY-EXT-05 User cancellation persists operation before Telegram call.
- PAY-EXT-06 Telegram cancellation timeout becomes UNKNOWN and blocks blind retry.
- PAY-EXT-07 Confirmed cancellation and local chain/subscription update finalize atomically.
- PAY-EXT-08 Admin and user cancellation resolve to the same canonical provider effect identity.
- PAY-EXT-09 Refund with auto-renew creates two distinct operations under one workflow_id.
- PAY-EXT-10 Refund operation is durably reserved before Telegram refund call.
- PAY-EXT-11 Uncertain refund response is reconciled from complete provider history before any retry.
- PAY-EXT-12 Refunding an older charge preserves a later active entitlement.
- PAY-EXT-13 Orphan refund-only payment does not grant entitlement.
- PAY-EXT-14 Audit append failure rolls back payment and operation finalization together.
- PAY-EXT-15 Stale worker cannot finalize after a newer fencing version.
- PAY-EXT-16 Incomplete provider history never resolves UNKNOWN to success or retryable failure.
- PAY-EXT-17 Telegram amount/refund semantics are not guessed or encoded into fingerprints prematurely.
- PAY-EXT-18 SQLite/PostgreSQL parity covers all payment + operation combined transactions.

## 7. Blocking findings and owner decisions

1. Existing refund path performs Telegram auto-renew cancellation before durable refund_pending reservation. P1 must reverse the persistence order by preparing durable operation/workflow state first.
2. Existing cancellation and refund calls have separate local synchronization steps. P1 must compose each confirmed provider effect with local finalization and ExternalOperation state/audit in one UoW.
3. Existing successful_payment flow has durable inbox, activation and inbox-finalization transactions. Preserve recoverability; do not collapse it without a separate acceptance proof.
4. Telegram refund amount sign/representation and recurring chain original-charge semantics remain unverified release gates.
5. G34 and O-113 legal/retention decisions remain pending.

## 8. Status

- Current payment callsites mapped: yes, static source review.
- Exact connection-bound Payment repository implementation: not present.
- ExternalOperation refund/cancellation wiring: not present.
- Payment + ExternalOperation atomic UoW: not implemented.
- Real SQLite/PostgreSQL tests: not run.
- Production/payment readiness: NOT ESTABLISHED.

This document is a migration map and acceptance packet only; it does not authorize implementation or execution.


## 9. G162 official Bot API clarification (2026-12-23)

The current official Bot API documentation establishes:
- getStarTransactions uses integer offset and limit 1–100, and documents chronological order; it does not document a total count, next_offset or snapshot-consistency guarantee.
- StarTransaction.id for refund transactions coincides with the original transaction identifier. Therefore matching this ID alone cannot distinguish the refund from the original incoming payment.
- Bot API StarTransaction has no documented refund flag, and its amount field has no documented refund-specific sign convention.
- RefundedPayment carries the original telegram_payment_charge_id, XTR currency and total_amount described as the total refunded price.
- editUserStarSubscription accepts the Telegram payment identifier for the subscription, but the Bot API method description does not explicitly require the first recurring charge ID.

The MTProto API separately documents a refund flag, cursor pagination and a first-payment charge_id rule for its own bot-cancellation method. These are not silently applicable to the Bot API methods used by the current project.

P1 consequence:
- A Bot API history scan that fails to find a refund must not be treated as proof of non-refund without a defensible completeness/retry-safety method.
- Refund history matching requires more than the matching transaction ID; use a durably received RefundedPayment event or other exact provider evidence where available.
- The amount sign convention for StarTransaction refunds remains unresolved.
- The canonical reference for editUserStarSubscription remains conditional until the exact Bot API chain reference behavior is verified.
- No live API experiment or production payment was performed.

Official sources: https://core.telegram.org/bots/api and https://core.telegram.org/api/subscriptions and https://core.telegram.org/api/payments.
