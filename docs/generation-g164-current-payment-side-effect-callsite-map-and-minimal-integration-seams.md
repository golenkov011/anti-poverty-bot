# G164 — Current payment side-effect callsite map and minimal integration seams

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: read-only inspection of current branch source; no implementation authorized.

## 1. Purpose and scope

G164 maps the current Telegram Stars refund and subscription auto-renew cancellation flows to the approved ExternalOperation P0 contracts and G158–G163 P1 plans. The goal is to identify the smallest safe integration seams, preserve existing payment integrity controls and avoid rewriting unrelated payment logic.

Inspected exact branch source:
- commercial.py
- commercial_storage.py
- external_operation.py
- external_operation_repository.py
- external_operation_coordinator.py
- transaction_uow.py

This is a static source map. It does not authorize or perform source edits, test edits, DDL/migrations, database inspection, Telegram API calls, GitHub Actions, production changes, deployment, merge or PR workflow changes.

## 2. Current source snapshot

Branch: integration/final-diagnostic-polling-postgres-2026-12-21

Readback blob SHAs:
- commercial.py — 7b5fdc0f84917926f5acb73321ba3a35fba60907
- commercial_storage.py — 60647b6dc62fd9d893e796fe3b53d9947ad2ef2a
- external_operation.py — d7afd92a65e29467398a275a87151cdcceb94f18
- external_operation_repository.py — 867adee80fe546f68f925e91ed4a977c47937eb0
- external_operation_coordinator.py — faa62ff875b5e3e972dd9346408c81e161e06ba3
- transaction_uow.py — 17bc1a32b33e597d9d50897866a68a82e83bed50

The P0 model, repository Protocol, coordinator and TransactionManager contracts exist. No concrete SQLite/PostgreSQL ExternalOperation adapter, shared concrete UoW, provider verifier, durable invocation-attempt ledger or trusted proof issuer was found in the inspected source snapshot.

## 3. Current cancellation flows

### 3.1 User command /cancel_subscription

Callsite: commercial.py, handler cancel_subscription (approximately lines 1190–1245).

Current sequence:
1. Read get_subscription_for_cancellation(user_id).
2. If no auto-renewing subscription, read current access and report state.
3. Call Telegram Bot API edit_user_star_subscription using subscription.telegram_charge_id.
4. If Telegram returns false or raises, do not update local state.
5. On provider success, call commercial_storage.mark_subscription_cancelled(user_id, telegram_charge_id).
6. Notify user; if local sync fails after Telegram success, warn not to repeat and require reconciliation.

Storage function: commercial_storage.py mark_subscription_cancelled (approximately lines 3484 onward).
- acquires payment_user_locks;
- on PostgreSQL uses SELECT ... FOR UPDATE;
- checks exact chain identity if shadow chain exists;
- updates exact subscription row;
- updates matching chain row if present;
- commits local changes atomically and preserves expiry.

Positive controls:
- subscription is read before external call;
- DB read failure is fail-closed;
- provider false/exception prevents local mutation;
- local sync checks exact charge and user;
- payment lock protects local sync;
- entitlement expiry is not shortened.

G164 finding CXL-01 HIGH:
- no durable ExternalOperation or invocation marker is created before edit_user_star_subscription;
- a crash/timeout after provider dispatch but before local sync leaves no canonical durable attempt record;
- user-facing warning is safe but depends on manual behavior and does not provide a queryable operation identity/fence.

Minimal seam:
- retain the existing pre-read and exact subscription context;
- prepare and claim a SUBSCRIPTION_AUTO_RENEW_CANCEL operation before Telegram;
- gateway durably transitions CLAIMED -> RUNNING/INVOCATION_STARTED before network I/O;
- invoke the existing Bot API method outside DB transaction;
- on confirmed response, use a shared transaction to update exact local subscription/chain state plus operation terminal state and audit;
- on uncertain response, preserve UNKNOWN and require provider-specific reconciliation;
- do not change expiry or grant/revoke access beyond current rules.

### 3.2 Admin chain cancellation /cancel_chain + /confirm_cancel_chain

Callsites: commercial.py around lines 1075–1185.
Storage:
- prepare_chain_cancel_confirmation
- claim_chain_cancel_confirmation
- list_chain_cancel_confirmations
- finish_chain_cancel_confirmation
- mark_telegram_subscription_chain_cancelled

Current sequence:
1. Admin requests exact initial_charge_id and user_id.
2. prepare_chain_cancel_confirmation verifies the chain exists, belongs to user and auto_renew is enabled; stores a pending second-step confirmation.
3. A separate confirm command claims the confirmation by changing pending -> processing with a 10-minute cutoff and rowcount check.
4. Handler re-reads exact chain; if no longer enabled, it attempts to finish confirmation and does not call Telegram.
5. Calls edit_user_star_subscription using initial_charge_id.
6. If Telegram result is uncertain, leaves confirmation processing to block blind repeat.
7. If Telegram confirms, mark_telegram_subscription_chain_cancelled updates subscription and chain exact rows atomically.
8. Calls finish_chain_cancel_confirmation, then reports preserved expiry.

Positive controls:
- exact chain identity is used;
- two-step admin confirmation;
- only one handler can claim pending confirmation;
- uncertain result leaves processing record and blocks repeat;
- local subscription and chain changes are atomic and preserve expiry.

G164 findings CXL-02 MED/HIGH:
- the processing confirmation is a bespoke lock, not a canonical ExternalOperation with fencing token, typed evidence or shared audit history;
- confirmation record combines operator authorization and in-flight attempt state;
- some early exits call finish_chain_cancel_confirmation without checking its bool result;
- after provider success, local chain sync and confirmation deletion are separate storage transactions; failure can leave a completed provider effect with a processing confirmation, requiring manual reconciliation;
- the provider chain reference is initial_charge_id, but G162 says Bot API docs do not explicitly establish first-charge semantics for editUserStarSubscription.

Minimal seam:
- preserve the two-step admin authorization as a separate authorization check;
- after authorization, create/claim the same canonical cancellation operation identity as the user cancellation path for the same provider effect;
- do not create a second provider-effect identity just because the actor is admin;
- use ExternalOperation attempt/fence as the in-flight lock; retain or retire the legacy confirmation table only under a separately approved migration plan;
- local chain/subscription update, operation success and audit event must commit together;
- unresolved Bot API chain-reference semantics remain a hard gate before freezing the identity tuple.

### 3.3 Subscription update webhook

Callsite: commercial.py subscription_updated (approximately lines 793–820).
Storage: sync_subscription_auto_renew.

Current behavior:
- failed state is not treated as cancellation;
- only active/canceled states are accepted;
- sync uses invoice payload and user ID;
- unmatched updates are ignored and logged;
- this is an inbound provider update, not an outgoing side effect.

Integration rule:
- do not wrap inbound webhook processing as an outgoing ExternalOperation;
- it may provide corroborating provider evidence or trigger reconciliation after exact matching;
- it must not create entitlement or cancellation success for a different chain;
- retain idempotent exact update behavior.

## 4. Current refund flow

Callsite: commercial.py admin_refund (approximately lines 1328–1525).

Current sequence:
1. Verify administrator.
2. Parse user_id and exact Telegram charge ID.
3. Read local payment by charge ID.
4. If no local payment, search Telegram Stars history for exact incoming invoice payment and create a refund-only orphan ledger record.
5. Verify payment user matches requested user.
6. If already refunded, reconcile local refund records without another provider call.
7. Accept only paid or refund_pending states.
8. For paid payment linked to an active auto-renewing subscription, call edit_user_star_subscription first.
9. If cancellation succeeds, update local subscription state.
10. Only after cancellation does the handler write payment status refund_pending.
11. For refund_pending, query Telegram Stars transaction history.
12. If history says refund already happened, finalize local refund.
13. Otherwise call refund_star_payment.
14. On false/exception, query transaction history again.
15. If confirmed, mark local payment refunded.
16. Notify user and admin.

Storage surfaces include:
- get_payment_by_charge_id
- record_orphan_star_payment_for_refund
- mark_payment_refund_pending
- mark_payment_refunded
- mark_subscription_cancelled
- payment event/review reconciliation functions.

Positive controls:
- admin-only command;
- exact user/charge matching;
- orphan record does not grant entitlement;
- refund_pending is persisted before refundStarPayment itself;
- uncertain result is not immediately treated as success;
- local finalization is idempotency-oriented;
- later valid entitlement is intended to be preserved.

G164 findings RFD-01 HIGH:
- for a linked auto-renewing subscription, provider cancellation is called before refund_pending is durably reserved;
- if cancellation succeeds and process crashes before local subscription sync or before refund_pending, no canonical operation record correlates the partial saga;
- cancellation and refund are distinct provider effects and must be two ExternalOperation records linked by workflow_id;
- reserve/prepare both operation identities before the first provider effect, while claiming/dispatching them sequentially according to saga policy;
- cancellation success must not itself mark refund successful.

G164 finding RFD-02 HIGH:
- _telegram_refund_confirmed returns True when a StarTransaction matches charge ID and receiver user. G162 establishes that Bot API StarTransaction.id for refund transactions coincides with original transaction ID; the current matcher also checks receiver user, but does not check a documented refund-specific discriminator, amount, invoice payload or durable RefundedPayment event. The Bot API object has no documented refund boolean and no documented refund-specific amount sign. This is not sufficient to issue trusted refund evidence under G160/G162.
- A history scan returning no match is treated as False and can proceed to another refund API call. The Bot API docs do not provide total count, next_offset or snapshot consistency; offset pagination with concurrent transactions cannot prove a complete absence. The current helper's 100-page bound is a safety bound, not proof of completeness.
- The current seen set is keyed by transaction id; because refund and original transaction may share an ID, it must not be used as an effect-identity discriminator.
- _find_telegram_invoice_payment_for_refund finds an incoming invoice payment using source.type/source.transaction_type/source.user and positive amount. This is an orphan payment discovery path, not proof of refund outcome. Keep its role separate from the refund verifier.

Required correction before P1 refund integration:
- no StarTransactions-only history match may produce trusted CONFIRMED_SUCCEEDED until Telegram Bot API supplies a verified refund-specific signal/contract;
- a durably received, exact RefundedPayment event is a stronger candidate signal and must be matched to charge ID, user, invoice payload, XTR and total_amount;
- a successful refundStarPayment True response may be used only if the exact invocation and response are durably recorded and the API response is accepted as operation-specific confirmation;
- timeout/lost response stays UNKNOWN unless exact trusted evidence resolves it;
- no history-only absence may enable automatic retry without a defensible completeness and retry-safety proof;
- preserve existing orphan-payment and no-entitlement behavior.

## 5. Existing payment inbox finalization is separate

Storage: mark_telegram_payment_event_processed(charge_id), approximately commercial_storage.py lines 1528–1585.
- reads event and checks status;
- takes payment_user_locks;
- re-reads event;
- calls _has_exact_committed_payment_entitlement;
- conditionally updates inbox event to processed;
- commits.

This is inbound successful_payment event finalization, not refund or cancellation operation finalization.
Do not collapse it into the new refund/cancellation operation handler. It is a useful pattern for exact evidence re-read under payment lock, but P1 integration should use a shared connection-accepting repository method rather than call a high-level helper that opens and commits its own connection.

## 6. Minimal canonical operation model

For the same provider effect, user and admin cancellation routes must resolve to one operation identity. Actor authorization is separate metadata and does not change the provider effect identity.

Suggested operation types:
- SUBSCRIPTION_AUTO_RENEW_CANCEL
- STARS_PAYMENT_REFUND

Suggested workflow:
- workflow_id groups the refund request and any required cancellation operation.
- cancellation identity is keyed by the exact subscription-chain provider reference after Bot API semantics are verified.
- refund identity is keyed by the exact original charge reference.
- both operations have independent status, lease, fence, provider evidence and audit events.
- preparing both operation identities is local persistence only; no provider effect occurs at prepare time.
- execute cancellation first only when the refund policy requires it; only after cancellation is verified and locally finalized should the refund operation be dispatched.
- a cancellation already confirmed/disabled is not repeated; the refund can proceed only after exact local state and operation evidence are reconciled.
- an UNKNOWN cancellation blocks refund dispatch until resolved according to policy.
- a refund UNKNOWN does not undo a successful cancellation.
- no auto-retry for UNKNOWN.

## 7. Recommended integration seams (minimal patch boundaries)

### commercial.py

1. cancel_subscription handler:
   - replace direct provider call segment with application service invocation;
   - preserve existing pre-read, user-facing responses and access expiry semantics.

2. admin_confirm_cancel_chain handler:
   - keep admin second-step authorization;
   - route provider effect through same cancellation application service as user path;
   - ensure same provider operation identity for the same chain.

3. admin_refund handler:
   - retain admin authorization and exact payment lookup;
   - split into refund workflow orchestrator plus cancellation sub-operation;
   - remove history-only retry decision only after a trusted replacement is implemented and tested;
   - retain orphan payment discovery as a separate read/recovery helper.

4. subscription_updated:
   - remain inbound update path; optionally call a narrow reconciliation application service after exact identity validation.

5. successful_payment:
   - remain inbound payment activation/inbox path; do not make ExternalOperation a source of entitlement.

### commercial_storage.py

Do not call existing high-level functions from inside the new UoW because they open get_db and commit internally.

Required new connection-accepting methods (names illustrative, not approved API):
- payment_repository.get_payment_for_refund_in(conn, charge_id)
- payment_repository.reserve_refund_pending_in(conn, exact_payment_identity)
- payment_repository.finalize_refund_in(conn, exact_payment_identity, provider_evidence)
- subscription_repository.set_auto_renew_disabled_in(conn, exact_chain_identity)
- payment_event_repository.get_refunded_payment_event_in(conn, charge_id)
- operation_repository.append_attempt_transition_in(conn, ...)
- operation_repository.finalize_operation_in(conn, ...)

All must share one connection/transaction, lock payment_user_locks first, enforce exact rowcounts/CAS and append audit atomically.

Do not modify mark_telegram_payment_event_processed as part of this refund/cancellation integration unless a separate callsite audit proves it is required.

## 8. Required integration sequence

1. Resolve G162 Bot API subscription-chain reference question.
2. Define exact RefundedPayment durable inbox/event persistence and its retention/deletion policy.
3. Approve G34/O-113 lifecycle, audit and retention decisions.
4. Approve P1 migration design and concrete TransactionManager/SQLite adapter.
5. Implement shared cancellation application service with invocation ledger and proof/evidence boundary.
6. Route user and admin cancellation through same service.
7. Implement exact refund operation and trusted evidence policy.
8. Reorder refund saga: prepare cancellation+refund identities before first provider call; dispatch cancellation only if required; reconcile and finalize; then dispatch refund.
9. Add adapter tests, crash/failure injection and provider response tests.
10. Perform controlled Telegram test-account validation under separate explicit approval.
11. Only then request separate production rollout approval.

## 9. Risk and regression matrix

| ID | Risk | Existing protection | Required acceptance |
|---|---|---|---|
| G164-CXL-01 | User cancellation crash after provider dispatch | Fail-closed DB read, exact local sync | Durable invocation record, UNKNOWN recovery |
| G164-CXL-02 | Admin confirmation not canonical operation | Two-step claim and processing lock | Same operation identity as user route |
| G164-CXL-03 | Local sync and confirmation cleanup split | Exact atomic local two-ledger update | Operation + chain + audit in one UoW |
| G164-RFD-01 | Cancellation before refund reservation | refund_pending before refund API | Both operation identities reserved before first provider effect |
| G164-RFD-02 | History false positive for refund | charge ID + receiver match | Exact trusted RefundedPayment/response evidence |
| G164-RFD-03 | History absence permits retry | 100-page bound and error fail-closed | No retry without complete authoritative absence proof |
| G164-RFD-04 | Duplicate cancellation/refund from concurrent admin commands | Existing confirmation / refund_pending checks | Canonical unique operation identity + lease/fence |
| G164-RFD-05 | Refund conflicts with later entitlement | Existing exact payment/chain and local checks | Preserve later entitlement under shared transaction |
| G164-OPS-01 | Inbound update confused with outbound effect | Separate handlers | Inbound events remain separate; exact matching only |
| G164-DB-01 | Nested independent commits | Existing helpers own get_db | Connection-accepting methods only within shared UoW |

## 10. Proposed acceptance tests (not authored or run)

- G164-T01 User cancellation creates one canonical operation before Telegram dispatch.
- G164-T02 Admin cancellation for same chain resolves to same operation identity.
- G164-T03 Admin confirmation authorization is not part of provider effect identity.
- G164-T04 Two concurrent cancellation requests cannot dispatch twice.
- G164-T05 Crash before invocation marker allows release only with durable proof.
- G164-T06 Crash after invocation marker leaves UNKNOWN and prevents blind retry.
- G164-T07 Provider false response does not mark cancellation successful.
- G164-T08 Provider timeout does not release lease or retry.
- G164-T09 Exact local subscription and chain updates plus operation success/audit are atomic.
- G164-T10 Paid expiry remains unchanged after auto-renew cancellation.
- G164-T11 Refund workflow reserves both cancellation and refund identities before first provider effect.
- G164-T12 Cancellation UNKNOWN blocks refund dispatch.
- G164-T13 Cancellation succeeded, refund not yet dispatched; crash resumes refund without repeating cancellation.
- G164-T14 Refund UNKNOWN does not undo cancellation.
- G164-T15 Exact RefundedPayment event confirms only matching charge/user/payload/currency/amount.
- G164-T16 StarTransaction ID+receiver without refund-specific verified semantics remains UNCLASSIFIABLE.
- G164-T17 Incomplete history never yields CONFIRMED_NOT_APPLIED.
- G164-T18 Later subscription entitlement is preserved after older payment refund.
- G164-T19 Orphan refund-only ledger never grants entitlement.
- G164-T20 Duplicate RefundedPayment events are idempotent.
- G164-T21 SQLite and PostgreSQL state transitions and rollback are equivalent.
- G164-T22 Inbound successful_payment processing remains independent of outbound ExternalOperation.
- G164-T23 Existing cancellation confirmation cannot authorize a different user/chain.
- G164-T24 A failed audit insert rolls back local operation and subscription/payment finalization.

No tests were authored or run in this generation.

## 11. Decisions still required

- Bot API chain reference after renewals for editUserStarSubscription.
- Exact trusted evidence source and persistence for RefundedPayment updates.
- Whether a durable True response from refundStarPayment is sufficient to finalize, and exact response/attempt binding.
- Retry policy for refund after an uncertain response when history cannot prove absence.
- G34/O-113 lifecycle, retention and deletion decisions.
- Approval of P1 schema, migration runner, shared UoW and concrete adapter implementation.
- Exact source/test implementation scope authorization.

## 12. Current state

- P0 contracts implemented; authorized isolated contract tests: 64 passed, 0 failed.
- G160–G163 design packets documented.
- G164 current source callsites and minimal integration seams mapped.
- Concrete ExternalOperation adapters: not implemented.
- Durable invocation-attempt ledger: not implemented.
- Trusted provider verifier: not implemented.
- Refund/cancellation handlers: unchanged.
- Database migrations: not created or run.
- Telegram API: no calls performed.
- Production/payment readiness: NOT ESTABLISHED.

No source, test, schema, database, Telegram, production, deployment, merge or PR workflow changes were made.
