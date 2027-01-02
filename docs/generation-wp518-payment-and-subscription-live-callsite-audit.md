# WP518 - payment and subscription live callsite audit

## Scope and baseline

Read-only audit of the current payment and subscription entry points after
WP517. The goal was to identify live bypasses of the Authorization Fence in
invoice creation, payment confirmation, refunds, manual recovery, subscription
updates and cancellation.

Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline: `79e255602c7cf2570801044b9617fe6ec9048146`

## Live route map

The active Telegram route module `commercial.py` imports the following
purpose-specific services for payment and subscription state transitions:

- `payment_confirmation_service`: durable receipt ingestion, fenced settlement,
  review promotion and exact reconciliation.
- `payment_intent_service`: invoice reservation, claim/RUNNING transition,
  completion and checkout claim.
- `payment_refund_service`: refund reservation, provider call and fenced
  finalization/reconciliation.
- `subscription_update_service`: durable update receipt ingestion, fenced
  application and cancellation-operation reconciliation.
- `subscription_cancellation_service`: cancellation ExternalOperation,
  review acknowledgement and Telegram cancellation orchestration.
- `commercial_storage`: manual recovery and cancellation-confirmation
  wrappers, now routed through purpose-bound UoWs.

No legacy direct mutation helper listed below is imported by the active
`commercial.py` route module. This is not a repository-wide proof that no
other module calls them; all references, including tests and secondary tools,
still require a complete callsite inventory before deletion.

## Fence and external-I/O findings

### Payment confirmation

- T1 `record_telegram_payment_event` persists the incoming provider receipt
  through a payment-inbox UoW without entitlement activation. This is
  intentionally receipt ingestion, not authorization to grant access.
- T2 settlement, review promotion, premium-plan creation and reconciliation
  acquire Authorization Fence before the payment scope.
- A blocked fence sends a confirmed charge to review rather than granting
  entitlement.
- Admin review first reads the event to locate its owner, then the service
  revalidates the exact event inside the fenced UoW.

### Invoice intent

- Reservation and PREPARED ExternalOperation creation are atomic under the
  fence/payment scope.
- Claim and RUNNING are persisted before Telegram invoice-link I/O.
- Provider completion is recorded in a separate fenced finalization UoW.
- The route does not call Telegram while holding the database transaction.

### Refund

- Refund reservation, identity checks and ExternalOperation preparation are
  performed under Fence then payment scope.
- Telegram refund I/O happens after the reservation transaction commits.
- Success, uncertain outcome and reconciliation are persisted in later UoWs.
- Finalization deliberately permits recording an already-confirmed provider
  result even if the fence became blocked after dispatch; it does not authorize
  a new refund dispatch.
- The orphan Stars marker introduced in WP515 uses the same fence-first refund
  UoW and does not grant entitlement.

### Manual recovery

- First-payment and renewal preparation, claim, release and recovery use the
  payment-recovery UoW.
- The wrappers obtain an owner locator and then lock Fence before payment scope;
  recovery capabilities re-read and validate the payment evidence inside the
  transaction.
- Blocked fences prevent new recovery or release transitions.
- Operator queue listing is read-only.

### Subscription updates and cancellation

- Incoming subscription update receipt ingestion is separate from application.
- Application acquires Fence then payment scope and revalidates the receipt,
  chain identity and ordering before changing local auto-renew state.
- A blocked fence permits only the already-received canceled state to be
  applied; other state changes are parked for review.
- Canceled-operation reconciliation is local-only, accepts only a durable
  processed canceled receipt, and leaves the ExternalOperation in NEEDS_REVIEW.
  It does not claim the provider event proves our cancellation request caused it.
- Cancellation reserve/claim/RUNNING is fenced; Telegram I/O occurs after the
  RUNNING transaction commits.
- WP517 moved confirmation preparation and claim into this same Fence-first
  cancellation UoW.

## Remaining legacy surface

The following direct-storage functions still exist in `commercial_storage.py`
and perform state writes without the newer purpose-bound Fence-first UoW:

- `create_payment_intent`
- `mark_payment_intent_failed`
- `claim_payment_intent_for_checkout`
- `record_confirmed_payment_for_review`
- `mark_telegram_payment_event_review`
- `mark_telegram_payment_event_processed`
- `mark_telegram_subscription_chain_cancelled`
- `mark_subscription_cancelled`
- `sync_subscription_auto_renew`
- `mark_payment_refund_pending`
- `mark_payment_refunded`
- `reconcile_payment_event_as_processed`

The active `commercial.py` route module does not import these helpers; the
current routes use the newer services/UoWs described above. Some helpers are
still imported by tests. They must not be deleted or modified solely on the
basis of this audit: perform a complete repository-wide callsite and test
dependency inventory first, then decide whether to remove, quarantine or
migrate each legacy API. In particular, test-only use does not establish that
a helper is safe for production use.

## WP517 test-quality correction

The WP517 two-connection test starts the account-close worker and signals an
Event immediately before calling `begin_account_close`. The signal proves the
worker reached the wrapper, but not that SQLite had already attempted the
competing write/lock acquisition while the preparation transaction was held.
The test exercises the intended ordering, but it is not a fully deterministic
proof of lock contention. WP517 documentation should therefore not describe
this test as a deterministic barrier test until the barrier is strengthened.

Recommended next test step: add an explicit observable barrier at the
transaction-manager/connection boundary so the test can prove the second
connection reached the write-begin attempt while the first UoW still holds its
transaction, without using sleeps as the correctness mechanism.

## Verification and boundaries

This package is a source-level audit only. No tests or compile checks were
run. No source code, SQL, schema, migration, production configuration, Neon,
Infrlo, Telegram, payment provider, Actions workflow, merge or deployment was
changed.
