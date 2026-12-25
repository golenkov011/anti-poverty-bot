# G131 — payment-first vertical slice: source map, patch boundaries and acceptance packet

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC SOURCE MAP / PATCH AND EXECUTION APPROVALS REQUIRED  
**Приоритет:** WP-PAY first, as previously directed  
**Основание:** G123–G130; current branch source snapshots.

## 1. Назначение и границы

G131 converts WP-PAY into a concrete, file/function-level implementation packet. It identifies the current payment source surface, target boundaries, required invariants, acceptance cases and the exact permissions needed before implementation.

This is documentation and source-reference analysis only. It does not modify source, tests, schema, databases, provider configuration, Telegram, production, PR topology or billing.

The payment domain remains independent from product generation ownership:
- payment operations use exact user + invoice payload + Telegram charge/transaction identity + subscription-chain identity;
- PAYMENT operations must not carry generation_id;
- a successful Telegram payment event is not interchangeable with entitlement activation;
- uncertain external outcomes remain UNKNOWN/review until exact evidence reconciles them.

## 2. Exact source baseline

Files were fetched from the target branch immediately before this packet:

| File | Blob SHA | Observed responsibility |
|---|---|---|
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e | payment tables, checkout claims, payment events, subscription chains, entitlement, recovery, cancellation and refund persistence |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 | Telegram Stars checkout/payment handlers, admin review/reconciliation, refund/cancel flows |
| external_operation.py | 18ab2b92b7b81efc3832c8810d95fb812cead97a | pure PAYMENT/PRODUCT/OPERATIONAL domain separation and operation states |
| external_operation_repository.py | 8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0 | operation repository/UoW Protocol |
| external_operation_coordinator.py | 6cfc0eb0027c28ee43996a2698cce61a9c0679f0 | coordinator Protocol and orchestration |
| generation_models.py | d81ae490e2e7f8b9386bd45042cf7b33520f96e4 | product generation context; must not be imposed on PAYMENT |

Line numbers below refer to the fetched source snapshot and may shift after any change. Re-fetch exact files and blob SHAs before patching.

## 3. Payment source map

### 3.1 Persistence and transaction boundary — commercial_storage.py

| Snapshot lines | Function | Responsibility / required review |
|---|---|---|
| 345 | create_payment_intent | Create exact invoice intent; validate plan, amount, payload uniqueness and owner |
| 397 | mark_payment_intent_failed | Fail an intent without corrupting paid/claimed states |
| 410 | get_payment_intent | Read exact payload intent |
| 419 | claim_payment_intent_for_checkout | Atomic per-user checkout claim, lease and query idempotency |
| 517 | activate_subscription | Exact payment-to-entitlement activation and chain update; critical atomicity boundary |
| 733 | record_confirmed_payment_for_review | Persist verified external transaction for restricted review without silently granting access |
| 848 | list_confirmed_payment_reviews | Bounded operator review queue |
| 872–945 | _payment_recovery_candidate / _first_payment_recovery_mode / prepare_payment_recovery_confirmation | Build exact first-payment recovery candidate and operator confirmation |
| 1018–1067 | claim/list/release/recover_confirmed_first_payment | Claim, release and execute confirmed first-payment recovery |
| 1264–1403 | record_telegram_payment_event; get/status; mark review/processed; list pending | Durable Telegram payment inbox and explicit event state |
| 1418–1442 | list/get_telegram_subscription_chain | Exact subscription-chain inspection |
| 1453–1584 | prepare/claim/finish chain cancellation; mark chain cancelled | Two-step admin cancellation and chain-state update |
| 1584–1600 | get_subscription / get_subscription_for_cancellation | Entitlement reads and cancellation-specific read |
| 3297 | mark_subscription_cancelled | Local cancellation synchronization by exact charge identity |
| 3345 | sync_subscription_auto_renew | Sync Telegram auto-renew state against exact payload/user |
| 3416–3467 | get_payment_by_charge_id / mark_payment_refund_pending / mark_payment_refunded | Refund lifecycle and entitlement preservation |
| 3691–3724 | prepare_payment_renewal_recovery_confirmation / recover_confirmed_renewal_payment | First recurring-payment recovery only, exact evidence required |
| 3845 | has_unresolved_payment_activity | Prevent new checkout while unresolved activity exists |
| 3882 | record_orphan_star_payment_for_refund | Record orphan external payment without granting entitlement |
| 3927 | reconcile_payment_event_as_processed | Mark inbox event processed only after exact persisted-state reconciliation |

### 3.2 Telegram handlers and external API boundary — commercial.py

| Snapshot lines | Handler/function | Responsibility / required review |
|---|---|---|
| 375–551 | _scan_unrecorded_paid_invoices; _telegram_history_confirms_orphan_first_payment; _scan_multiple_paid_invoice_payloads | Paginated Stars history evidence; never infer or activate access from incomplete scan |
| 552 | _has_unrecorded_paid_invoice | Guard against unrecorded external paid invoice |
| 712 | validate_pre_checkout | Validate exact invoice payload/user/currency/amount and current intent before Telegram approval |
| 758 | subscription_updated | Receive auto-renew state updates and sync exact subscription identity |
| 789 | successful_payment | Record verified payment event, enforce idempotency and separate event receipt from entitlement activation |
| 983–1074 | admin_chain_cancel_pending / admin_prepare_chain_cancellation / admin_confirm_chain_cancellation | Restricted chain review and two-step cancellation |
| 1157 | cancel_subscription | User cancellation; exact active subscription and Telegram/local synchronization |
| 1220–1295 | _find_telegram_invoice_payment_for_refund / _telegram_refund_confirmed / admin_refund | Exact transaction lookup, external refund call and confirmed refund finalization |
| 1716–2195 | admin_payment_reconcile through payment_support | Operational payment queues, reviews, recoveries, event reconciliation, chain audit and support |
| 3680–3779 | admin_prepare_payment_renewal_recovery / admin_confirm_payment_renewal_recovery / admin_reconcile_chain_cancellation | Recurring payment recovery and uncertain cancellation reconciliation |
| 3845 | admin_reconcile_payment_event | Exact event-to-ledger/entitlement reconciliation |

The above map is not proof every path is correct at runtime. It is the patch review boundary.

## 4. Proposed vertical-slice decomposition

### WP-PAY-1 — Payment identity and repository boundary

Target:
- introduce a payment-owned immutable context/identity contract only after explicit source approval;
- route current payment persistence calls through one payment repository/UoW;
- keep PaymentContext independent from UserDataContext/generation_id;
- preserve current exact Telegram payload and charge identity; never merge chains by user_id alone.

Acceptance:
- same user with two distinct invoice payloads cannot cross-activate;
- identical charge replay is idempotent;
- a charge belonging to another user/payload/currency/amount is rejected and reviewed;
- no PAYMENT operation contains generation_id;
- rowcount/CAS failures roll back the entire local state transition.

### WP-PAY-2 — Checkout and pre-checkout

Target functions:
- create_payment_intent;
- claim_payment_intent_for_checkout;
- get_payment_intent;
- has_unresolved_payment_activity;
- validate_pre_checkout.

Acceptance:
- two concurrent checkout attempts for one user cannot create competing active claims;
- expired lease can be safely reclaimed under exact fencing;
- duplicate Telegram query ID is idempotent;
- payload, user, currency, amount and configured plan price must all match;
- unresolved paid/review/UNKNOWN activity blocks another checkout;
- no external API call occurs while a database transaction/lock is held.

### WP-PAY-3 — Successful payment and entitlement activation

Target functions:
- successful_payment;
- record_telegram_payment_event;
- record_confirmed_payment_for_review;
- activate_subscription;
- reconcile_payment_event_as_processed;
- get_subscription.

Acceptance:
- event receipt and entitlement activation are distinct auditable transitions;
- duplicate update/charge does not extend or duplicate entitlement;
- delayed verified first payment can be recovered only under exact intent and payment evidence;
- mismatched or orphan paid invoice never grants access;
- processed status is written only after exact payment + entitlement + chain match;
- local transaction failure leaves a recoverable event, not partial entitlement.

### WP-PAY-4 — Subscription chain integrity and cancellation

Target functions:
- list/get_telegram_subscription_chain;
- prepare/claim/finish_chain_cancel_confirmation;
- mark_telegram_subscription_chain_cancelled;
- cancel_subscription;
- mark_subscription_cancelled;
- sync_subscription_auto_renew;
- admin_reconcile_chain_cancellation.

Acceptance:
- each chain is identified by its exact initial charge/payload and subsequent charge history;
- cancellation of one chain cannot cancel another chain owned by the same user;
- Telegram confirmation and local synchronization are separate outcomes;
- API timeout/ambiguous result becomes UNKNOWN/pending reconciliation, never blind retry;
- local entitlement remains available through the paid expiry unless exact verified policy says otherwise;
- exact rowcount and locking are enforced.

### WP-PAY-5 — Refund and orphan handling

Target functions:
- get_payment_by_charge_id;
- mark_payment_refund_pending;
- mark_payment_refunded;
- _find_telegram_invoice_payment_for_refund;
- _telegram_refund_confirmed;
- admin_refund;
- record_orphan_star_payment_for_refund.

Acceptance:
- refund is tied to exact Telegram charge ID and matching user/payment;
- pending refund does not prematurely erase entitlement;
- finalization is idempotent;
- refund of an older payment does not revoke a later independently valid entitlement;
- uncertain Telegram result remains pending until history/evidence reconciliation;
- orphan payment is recorded for review/refund and never silently converted into a subscription.

### WP-PAY-6 — First and recurring payment recovery

Target functions:
- _scan_unrecorded_paid_invoices and supporting history scanners;
- prepare/claim/release/recover_confirmed_first_payment;
- prepare_payment_renewal_recovery_confirmation;
- recover_confirmed_renewal_payment;
- admin recovery handlers.

Acceptance:
- pagination limits and incomplete-history detection are explicit;
- a history scan does not itself activate a subscription;
- first recurring recovery requires exact first-recurring evidence and operator verification of auto-renew state;
- expired/mismatched/reused confirmation cannot grant entitlement;
- confirmation is idempotent and scoped to exact charge/admin;
- recovery uncertainty is surfaced to operator and user without a blind retry.

### WP-PAY-7 — Operational evidence and reconciliation

Target functions:
- list_pending_telegram_payment_events;
- list_confirmed_payment_reviews;
- list_payment_recovery_confirmations;
- list_chain_cancel_confirmations;
- admin_payment_reconcile;
- admin_payment_review;
- admin_payment_events;
- admin_subscription_audit;
- admin_reconcile_payment_event.

Acceptance:
- all queues are bounded and paginated;
- operator commands are admin-only and read-only unless explicitly confirming a specific action;
- review never grants entitlement;
- audit detects multiple paid payload chains without mutating them;
- every reconciliation records exact evidence and a deterministic outcome;
- logs contain no bot token, payment secrets or full sensitive payload.

## 5. Schema boundary — S-PAY

G119 identifies nine PAYMENT tables in the current source inventory. G128 requires their exact live inventory and ownership confirmation before migration.

The reviewed initializer in commercial_storage.py creates/updates:
- payment_intents;
- payment_user_locks;
- payments;
- telegram_subscription_chains;
- subscription_cancel_confirmations;
- confirmed_payment_reviews;
- telegram_payment_events;
- payment_recovery_confirmations;
- subscriptions.

Required future schema review:
- primary/unique keys for payload, charge and initial chain identity;
- exact owner consistency across intent, event, payment, chain and subscription;
- indexes for bounded pending/reconciliation queues;
- concurrency-safe payment mutex/claim fencing;
- state allowlists and timestamps;
- SQLite/PostgreSQL nullability, unique, partial-index and transaction parity;
- migration checksum/version and recovery semantics.

Do not attach generation_id to these payment-owned tables. Do not edit init_commercial_db to append a complex generation/consent/archive migration. A separate controlled migration runner is required by G128 design.

## 6. Cross-cutting transaction and external-call rules

1. Payment lock order remains payment mutex → exact intent/event/payment/chain/subscription rows.
2. Do not acquire a product generation lock inside a PAYMENT operation.
3. Do not hold DB transaction/lock across Telegram API or other network I/O.
4. Persist intent/authorization before external call; persist verified outcome after it.
5. Timeout is not proof of no effect. UNKNOWN requires exact external evidence and reconciliation.
6. Every state transition checks expected prior status, exact identity and affected row count.
7. A failed local synchronization after external success must produce a recoverable review state and clear operator instruction not to repeat the external action.
8. User-facing messages must distinguish confirmed, pending, and unknown outcomes.

## 7. Required test and evidence matrix

The following are planned tests, not executed results.

| Test group | Minimum cases | Required evidence |
|---|---|---|
| Checkout concurrency | competing same-user checkouts; two users; lease expiry; duplicate query ID | isolated DB concurrency output and final row state |
| Pre-checkout validation | wrong payload/user/currency/amount/plan; expired intent; unresolved activity | handler/service tests and no unintended Telegram approval |
| Payment inbox | duplicate update; delayed event; event replay; DB failure after receipt | event rows and idempotent replay output |
| Entitlement | exact initial payment; duplicate charge; wrong chain; expired intent; orphan paid invoice | before/after subscription + chain evidence |
| Chain isolation | multiple payload chains for same user; cancel exact chain; timeout and reconcile | exact chain/charge identity and unaffected sibling chain |
| Refund | pending; confirmed; timeout; duplicate finalization; older payment refund with newer entitlement | payment/subscription state and Telegram history evidence |
| Recovery | first payment; first recurring; wrong charge; expired confirmation; changed auto-renew; incomplete pagination | review record, confirmation state and no false activation |
| Authorization | admin-only commands; unauthorized user; review vs confirm separation | permission tests and audit record |
| Cross-engine parity | SQLite and PostgreSQL for all state semantics | same contract suite and normalized state comparison |
| Failure injection | crash before/after external call; DB unavailable before/after; CAS conflict; partial operator flow | deterministic recovery and no duplicate external action |

Tests may run only after separate explicit test permission and within the approved isolated environment. Existing GitHub Actions quota and run restrictions remain in force.

## 8. Required owner decisions and permissions

### Decisions still blocking implementation

- D-02: operator reconciliation evidence ownership/retention.
- G34: lifecycle state machine and operation authorization boundaries where payment interacts with account closure.
- D-05 is relevant only where payment entitlement and AI quota/accounting interact; it does not change payment identity.
- O-113-01..10: retention/legal decisions for payment-related personal data and review evidence, where applicable.
- Final tariff prices, Stars configuration, refund/support terms and legal/operator setup remain unapproved.

### Exact approvals needed before execution

| Action | Required separate approval |
|---|---|
| Edit commercial_storage.py payment functions | explicit source patch approval naming this file and allowed functions |
| Edit commercial.py payment handlers | explicit source patch approval naming this file and allowed handlers |
| Create payment repository/context/adapter modules | explicit approval naming each new path and scope |
| Add/alter payment DDL or migration runner | explicit schema/DDL approval naming migration and target DB |
| Inspect Neon test DB or write test fixtures | explicit permission for exact test branch and read/write scope |
| Run local/runtime tests or GitHub Actions | explicit test/run approval; current Actions quota/run restriction still applies |
| Call Telegram payment/refund/subscription APIs | explicit external-action approval and exact operation |
| Change production/Infrlo/Neon production or deploy | separate production approval; not included in this packet |

A general «Продолжай» does not grant these permissions.

## 9. Recommended execution order after approval

1. Freeze exact source snapshots and write a minimal patch plan for WP-PAY-1/2.
2. Implement and verify the payment-owned contract/adapter without changing user-facing tariff behavior.
3. Migrate checkout/pre-checkout and payment inbox/activation as one coherent atomic slice.
4. Migrate chain cancellation, refunds and recovery with UNKNOWN handling.
5. Add isolated SQLite/PostgreSQL contract and failure-injection tests.
6. Close WP-PAY only after all payment caller rows in G54 are VERIFIED or explicitly owner-exempt.
7. Proceed to the dependent lifecycle/product slices without mixing payment keys with generation ownership.

No implementation step is authorized by G131 itself.

## 10. Current conclusion

Payment functionality has a substantial existing implementation and detailed safety logic, but the reviewed runtime still calls commercial_storage.py directly from commercial.py; the external-operation PAYMENT repository/coordinator is not proven wired to those paths. The next engineering step is therefore not to rewrite working payment rules wholesale, but to introduce a narrow payment boundary while preserving and testing the existing charge, chain, idempotency, refund and recovery invariants.

**G131 is a planning artifact only. No payment code was changed and no payment test was run.**
