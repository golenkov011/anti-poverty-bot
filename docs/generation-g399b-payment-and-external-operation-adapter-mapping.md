# G399-B — Payment and ExternalOperation adapter mapping

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G148, G203, WP-B2, WP-B4, G371-G383, G395-G399-A
Scope: source-only method/caller mapping for SQLite payment, refund, subscription-update, ExternalOperation and readiness capabilities. No code changes, PostgreSQL implementation, GRANT SQL, database access or test execution.

## 1. Status

**Status: PAYMENT_ADAPTER_MAP_V1 — SOURCE REVIEW ONLY — NOT A COMPLETE PRIVILEGE MANIFEST.**

G399-B maps the payment-related capability families to their visible SQL table/column surface and transaction-purpose boundary. It complements G399-A's USER_DATA map.

The source review does not prove that the SQLite adapter behavior is valid on PostgreSQL. It does not produce a target-specific role grant plan, nor does it authorize schema execution. Exact query projections and predicates are summarized below; any final privilege artifact must be derived from the source statements and verified against PostgreSQL adapter implementations and tests.

## 2. Source snapshot

| File | Blob SHA | Scope |
|---|---|---|
| `sqlite_payment_capabilities.py` | `01b2fff1ad5b30e1bd710d952969adffd8a29299` | SQLite fence, payment, refund, payment intent, inbox, subscription update/cancellation, settlement, ExternalOperation and readiness adapters |
| `transaction_uow.py` | `046d6f5a2cf9988628820a004fe50703cd9231b9` | Transaction-purpose and capability contracts |
| `payment_confirmation_service.py` | `f34c54604cfffc9a8a45f958d171f769b160682b` | Durable payment receipt and settlement orchestration |
| `payment_intent_service.py` | `cbf8202fc7674f1ccae1d7b6e4d13af1ade4d345` | Invoice intent + ExternalOperation orchestration |
| `subscription_update_service.py` | `2ad074096594ec023a3a69ae85325a03922d0c5f` | Subscription update receipt/application/cancellation reconciliation |
| `external_operation_repository.py` | `31341316a8b609f90304b8034ef9c4d74caeb3bd` | Backend-neutral ExternalOperation persistence protocol |
| `external_operation_coordinator.py` | `690b3d61d71437d3961c8566cfad4012cf360907` | Operation state transitions and audit orchestration |
| `commercial.py` | `818bf7c2d5bb434e8432f79e1f141365acb7f225` | Telegram handlers, admin review/reconciliation and payment-support flows |

## 3. Transaction-purpose boundaries

`TransactionPurpose` currently defines:
- `PREPARE`, `CLAIM`, `FINALIZE`, `RECONCILE`;
- `INBOX_RECEIVE`;
- `SUBSCRIPTION_UPDATE_RECEIVE`;
- `SUBSCRIPTION_UPDATE_APPLY`;
- `SUBSCRIPTION_CANCELLATION`;
- `REFUND`;
- `USER_DATA`;
- `READINESS`.

The payment manager rejects `READINESS` and unknown purposes. `READINESS` is read-only. Inbox-receive purposes are write-capable but intentionally do not receive entitlement-settlement capabilities. USER_DATA is a separate capability family. These are not interchangeable grants.

The SQLite capability builder composes distinct sets:
- payment PREPARE/CLAIM/FINALIZE/RECONCILE: Authorization Fence, payment lock-order capability, PaymentIntent, ExternalOperation repository and settlement, with cancellation/update application exposed only in the cancellation purpose where configured;
- REFUND: Authorization Fence, payment lock-order capability, ExternalOperation repository and refund capability;
- INBOX_RECEIVE: payment event receipt capability only;
- SUBSCRIPTION_UPDATE_RECEIVE: subscription update inbox capability only;
- SUBSCRIPTION_UPDATE_APPLY: Authorization Fence, payment lock-order and subscription-update application;
- SUBSCRIPTION_CANCELLATION: fenced payment, cancellation and update-application capabilities;
- READINESS: read-only SQLite schema readiness capability.

The PostgreSQL builder and adapters are not implemented. This matrix describes the SQLite composition contract, not production PostgreSQL support.

## 4. Authorization Fence and payment lock

### 4.1 Authorization Fence

Class: `SQLiteAuthorizationFenceCapability`.

| Method | SQL surface | Operation |
|---|---|---|
| `_read` / `lock_authorization_fence` | `user_authorization_fences(user_id,authorization_version,dispatch_blocked,reason,updated_at)` | SELECT |
| `read_authorization_fence_snapshot` | same fence fields | SELECT |
| `transition_authorization_fence` | `user_authorization_fences(authorization_version,dispatch_blocked,reason,updated_at)`, predicate on `user_id,authorization_version` | UPDATE/CAS |

The capability requires an active caller-owned transaction and records fence-first ordering in the shared SQLite lock-order object. PostgreSQL must provide an explicit row-lock/CAS implementation with the same version check and affected-row semantics.

### 4.2 Payment scope lock

Class: `SQLitePaymentTransactionCapability`.

`lock_payment_scope(user_id)` validates/records the required lock order through `SQLiteTransactionLockOrder`; this adapter method issues no SQL itself. SQLite transaction locking supplies the current serialization substrate. This must not be copied literally to PostgreSQL: the PG adapter needs a deliberate same-user payment serialization mechanism (for example a stable row lock with a defined creation/absence strategy) and must preserve Authorization Fence before payment lock. No such PG mechanism is approved or implemented by this source map.

## 5. Refund capability

Class: `SQLitePaymentRefundCapability`.

| Method | Tables and columns observed | Operation |
|---|---|---|
| `get_payment_for_refund` | `payments(user_id,charge_id,payload,plan,currency,amount,status)` | SELECT |
| `list_refund_chain_candidates` | `telegram_subscription_chains` identity/plan/currency/amount/last-charge/state fields; joined `payments(charge_id,user_id,...)` | SELECT with LEFT JOIN |
| `_current_status` | `payments(user_id,charge_id,payload,plan,currency,amount,status)` | SELECT |
| `mark_refund_pending` | `payments(status)`, constrained by user, charge, payload, plan, currency, amount and prior state | UPDATE/CAS |
| `_reconcile_refund_inbox` | `confirmed_payment_reviews(status,resolved_at)`; `telegram_payment_events(user_id,payload,currency,amount,status,failure_reason)` | SELECT + UPDATE |
| `finalize_refund` | `payments(status)`; `subscriptions(status,auto_renew,updated_at,last_payment_charge_id,user_id)`; `telegram_subscription_chains(state,review_reason,updated_at,user_id,invoice_payload,plan,currency,amount)` | UPDATE |
| `reconcile_refunded_payment` | payment snapshot and provider-event reconciliation state | SELECT/UPDATE through the refund capability |

Important workflow boundary:
1. Authorization Fence and payment lock are acquired before refund reservation.
2. Payment moves from paid to `refund_pending` in the same local transaction as the ExternalOperation reservation (the orchestration service owns that combined UoW).
3. Provider/Telegram refund call occurs outside the database transaction.
4. A confirmed provider result is finalized atomically with payment/refund ledger state and operation state.
5. Ambiguous or contradictory evidence remains in review; absence from provider history is not proof that no refund happened.

The refund adapter's SQL access is not permission for generic payment-state updates. Its predicates, payment identity snapshot and operation fencing must remain enforced by the capability.

## 6. Payment intent and premium plan capability

Class: `SQLitePaymentIntentCapability`.

| Method | Tables and columns observed | Operation |
|---|---|---|
| `reserve_payment_intent` | `payment_intents(user_id,status,created_at,payload,plan,currency,amount)` | SELECT + UPDATE expired intents + INSERT |
| `claim_payment_intent_for_checkout` | `payment_intents(status,created_at,checkout_claimed_at,checkout_query_id,plan,payload,user_id,currency,amount)`; `subscriptions(user_id,status)` | SELECT + UPDATE |
| `mark_payment_intent_failed` | `payment_intents(status,payload,user_id)` | UPDATE/CAS |
| `create_premium_plan` | `privacy_acceptances(user_id,version)`; `payments(charge_id,user_id,status)`; `subscriptions(user_id,status,expires_at)`; `action_plan_revisions`; `action_tasks`; `task_reminders` | SELECT + INSERT + UPDATE |

`create_premium_plan` is a cross-domain payment-finalization capability: it checks exact payment evidence, privacy acceptance and active subscription state before atomically creating the plan revision, tasks and reminders. It must not be exposed as generic CRUD over task or payment tables.

Invoice intent lifecycle:
- reserve: `PREPARE` transaction locks fence/payment scope, reserves legacy payment intent and prepares ExternalOperation in one UoW;
- start: `CLAIM` transaction validates operation ownership/status and claims a lease before provider dispatch;
- finish: `FINALIZE` transaction updates operation and, for retryable failure, the matching payment intent;
- checkout claim: only a previously successful, correctly fingerprinted invoice-link operation can claim the matching payment intent.

Raw provider references are represented through versioned HMAC aliases/fingerprints. The raw invoice payload must not be copied into an ExternalOperation fingerprint or audit evidence.

## 7. Telegram payment inbox and settlement

### 7.1 Payment event receipt

Class: `SQLitePaymentEventCapability`.

| Method | Table and columns | Operation |
|---|---|---|
| `record_event` | `telegram_payment_events(charge_id,payload,user_id,currency,amount,is_recurring,is_first_recurring,expires_at,status,received_at)` | INSERT-if-absent, then compare immutable receipt |
| `get_event_status` | `telegram_payment_events(charge_id,status)` | SELECT |

This is T1 receipt persistence in the dedicated `INBOX_RECEIVE` UoW. It intentionally does not grant the event handler entitlement mutation or payment settlement capability.

### 7.2 Payment settlement

Class: `SQLitePaymentSettlementCapability`.

| Method | Tables and columns observed | Operation |
|---|---|---|
| `_consume_refunded_payment_event` | `payments(charge_id,payload,user_id,currency,amount,status)`; `telegram_payment_events(status,failure_reason,processed_at)` | SELECT + UPDATE |
| `_review` | `confirmed_payment_reviews`; `telegram_payment_events`; `payment_intents`; `payments`; `telegram_subscription_chains` | SELECT + INSERT + UPDATE |
| `record_confirmed_payment_review` | `telegram_payment_events`; `confirmed_payment_reviews` | SELECT + INSERT/UPDATE |
| `settle_confirmed_payment` | `telegram_payment_events`; `payment_intents`; `payments`; `subscriptions`; `telegram_subscription_chains`; possible review rows | SELECT + INSERT + UPDATE |
| `create_premium_plan` | consent, payment proof, subscription, plan revision, tasks and reminders | SELECT + INSERT + UPDATE |

T2 settlement runs in a `FINALIZE` payment UoW after the Authorization Fence and payment lock are acquired. The capability verifies the durable event and intent/charge relationship, preserves idempotency, handles recurring/renewal metadata, updates payment and subscription-chain state, and marks the event processed only as part of the same transaction. Conflicts and incomplete proof go to review; they do not automatically grant an entitlement.

The T1 receipt and T2 settlement must remain separate transactions. A database role cannot make an untrusted incoming Telegram update equivalent to a verified successful payment.

## 8. Subscription update inbox and application

### 8.1 Durable receipt

Class: `SQLiteSubscriptionUpdateInboxCapability`.

| Method | Table and columns | Operation |
|---|---|---|
| `record_update` | `telegram_subscription_update_inbox(bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,digest_key_version,state,status)` | INSERT-if-absent + immutable identity comparison; conflict may set needs_review |
| `get_update_receipt` | same receipt fields including sequence/failure metadata | SELECT |
| `record_conflict` | `telegram_subscription_update_conflicts(bot_identity,update_id,user_id,incoming_fingerprint,received_at)` | INSERT-if-absent |

T1 stores a versioned HMAC reference, not the raw invoice payload. It uses the dedicated `SUBSCRIPTION_UPDATE_RECEIVE` transaction and does not apply the update or alter entitlements.

### 8.2 Fenced local application

Class: `SQLiteSubscriptionUpdateApplicationCapability`.

| Method | Tables and columns observed | Operation |
|---|---|---|
| `get_update_receipt` | `telegram_subscription_update_inbox` receipt identity/state/digest fields | SELECT |
| `list_chain_candidates` | `telegram_subscription_chains`; joined `payments`; joined `subscriptions` | SELECT |
| `list_pending_updates` | `telegram_subscription_update_inbox(user_id,status,received_at,update_id)` | SELECT |
| `mark_update_review` | `telegram_subscription_update_inbox(status,failure_reason,chain_initial_charge_id)` | UPDATE |
| `apply_update` | chain identity/state; paid `payments`; active `subscriptions`; inbox sequence and pending receipts; chain/subscription auto_renew fields | SELECT + UPDATE |

T2 application uses a separate fenced transaction, validates the HMAC receipt against exactly one chain candidate, checks update ordering and pending conflicts, and only then applies the narrow auto-renew transition. A blocked Authorization Fence may permit only the previously specified confirmed-cancellation case. Other blocked states remain review-only.

The adapter must not be translated into broad UPDATE access to all subscription or chain rows. The PostgreSQL implementation must preserve exact chain/user identity, ordering, receipt status and affected-row assertions.

## 9. Subscription cancellation

Class: `SQLiteSubscriptionCancellationCapability`.

| Method | Tables and columns observed | Operation |
|---|---|---|
| `get_cancellation_snapshot` | `telegram_subscription_chains`; `subscriptions`; `payments` including pending-refund existence check | SELECT with JOIN/EXISTS |
| `disable_auto_renew` | `telegram_subscription_chains(auto_renew,state,updated_at)`; `subscriptions(auto_renew,updated_at)` | UPDATE/CAS |

This capability is not the same as processing an incoming `BotSubscriptionUpdated` event. Provider cancellation/auto-renew side effects are performed outside DB transactions by the service/orchestrator; local state transitions are fenced and reconciled with durable ExternalOperation evidence. A canceled update without causal proof that our operation caused it must not be treated as proof of our cancellation.

## 10. ExternalOperation repository

Class: `SQLiteExternalOperationRepository`.

| Method | Tables and columns observed | Operation |
|---|---|---|
| `_read` / `get_operation` | `external_operations` record fields | SELECT |
| `_append_audit` | `external_operation_audit_events(event_id,operation_id,domain,action_code,prior_status,resulting_status,actor_ref_hash,evidence_ref_hash,created_at)` | SELECT existing event + INSERT append-only event |
| `_insert_alias` | `external_operation_identity_aliases(domain,user_id,provider,operation_type,external_reference_hash,reference_algorithm_version,reference_key_version,operation_id,created_at)` | INSERT-if-absent + SELECT identity |
| `get_operation_by_workflow` | `external_operations(domain,user_id,workflow_id,operation_type,created_at,operation_id)` | SELECT |
| `get_operation_by_identity` | `external_operation_identity_aliases` identity columns | SELECT |
| `register_identity_aliases` | aliases + audit events + operation row | INSERT/SELECT within caller UoW |
| `insert_operation_if_absent` | `external_operations` full immutable identity/envelope plus mutable state/lease fields; aliases; audit | SELECT + INSERT |
| `claim_operation` | `external_operations` mutable status/attempt/fencing/lease fields with operation/status/version predicate; audit | UPDATE/CAS + audit INSERT |
| `transition_operation` | same operation state fields with operation/status/lease-token/fencing predicate; audit | UPDATE/CAS + audit INSERT |
| `release_expired_claimed_operation` | operation status/attempt/fencing/lease fields | UPDATE/CAS + audit INSERT |
| `expire_running_operation` | operation status/lease fields | UPDATE/CAS + audit INSERT |
| `mark_operation_needs_review` | operation status/fencing/lease fields | UPDATE/CAS + audit INSERT |
| `reconcile_unknown` | operation status/updated/completed fields | UPDATE/CAS + audit INSERT |

Security invariants:
- ExternalOperation row mutations and audit append happen in the same caller-owned transaction.
- Audit rows are append-only and must not be updated/deleted by application runtime.
- External references are represented by versioned HMAC digests/aliases; raw Telegram charge IDs and invoice payloads must not enter fingerprints.
- Every state transition is fenced by expected status, lease token and/or fencing version as required by that transition.
- Operation state does not itself prove a provider-side effect; evidence must be verified before reconciliation.
- Refund/payment and subscription cancellation workflows must retain their distinct operation types, identities and state transitions.

### 10.1 Notification outbox gap

The backend-neutral `ExternalOperationRepository` protocol includes `enqueue_notification` and `list_due_operations` contracts. The inspected `SQLiteExternalOperationRepository` implementation in `sqlite_payment_capabilities.py` does not expose these methods, and the inspected service/coordinator path does not call them.

G395's PostgreSQL DDL includes `external_operation_notifications`, and the SQLite readiness required-object inventory includes that table name. However, the inspected SQLite adapter has no notification-row INSERT/claim/acknowledgement implementation. This is an implementation coverage gap or intentionally dormant schema component; it must be resolved explicitly before treating the outbox table as a working durable notification subsystem. Do not invent runtime grants or claim notification delivery is implemented.

## 11. Readiness capability

Class: `SQLiteExternalOperationReadinessCapability`.

Observed SQL:
- `sqlite_master(type,name)` read to inventory SQLite tables/indexes/triggers;
- `schema_migrations(schema_version)` read for the latest schema version.

The capability checks required schema objects/columns and the expected SQLite ExternalOperation schema version, and returns a typed readiness status. Its result includes an explicit not-yet-verified fingerprint reason where applicable.

This is SQLite-only readiness. It is not the G396 PostgreSQL 17 structural fingerprint collector, not a PostgreSQL role/security check, and not proof of G374/G376/G395 migrations on a PostgreSQL target.

## 12. Service and handler caller paths

### 12.1 Invoice link / payment intent

`payment_intent_service.py`:
- `reserve_payment_invoice_operation`: payment `PREPARE` UoW; fence/payment lock; reserve legacy intent and ExternalOperation PREPARED atomically.
- `start_payment_invoice_operation`: `CLAIM` UoW; validates ownership and claims a lease before the Telegram invoice-link request.
- `finish_payment_invoice_operation`: `FINALIZE` UoW; transitions the exact owned operation; failure intent update occurs in the same transaction.
- `claim_payment_intent_checkout`: `CLAIM` UoW; only accepts a successful matching operation/fingerprint before local checkout claim.

### 12.2 Telegram successful payment

`payment_confirmation_service.py`:
- `record_telegram_payment_event`: T1 `payment_inbox_unit_of_work`, durable receipt only.
- `review_telegram_payment_event`: fenced `FINALIZE` UoW; payment event is parked for review.
- `settle_telegram_payment_event`: T2 fenced `FINALIZE` UoW; atomic payment/intent/subscription/chain/event settlement.
- `create_premium_plan_for_payment`: fenced `FINALIZE` UoW; exact paid-charge and privacy proof before creating the paid plan.

### 12.3 Subscription updates and cancellation reconciliation

`subscription_update_service.py`:
- `record_subscription_update`: T1 `subscription_update_inbox_unit_of_work`; HMAC receipt only.
- `apply_subscription_update`: T2 `subscription_update_application_unit_of_work`; fence + payment scope lock; HMAC-to-chain matching and ordered local state transition.
- `reconcile_canceled_subscription_operation`: cancellation-purpose UoW; verifies processed canceled receipt, chain, pending updates, local cancellation snapshot and exact ExternalOperation identity/fingerprint before reconciliation.

### 12.4 Commercial handlers

`commercial.py` registers the public purchase, pre-checkout, successful-payment and subscription-updated handlers, and the owner/admin payment, refund, cancellation, recovery and ExternalOperation review/reconciliation flows. These handlers are orchestration surfaces; they should not receive raw SQL or generic table privileges.

The current module also imports a large number of direct legacy storage functions. This document maps the typed service path, not every administrative or compatibility call. G399-C must finish handler/worker reachability and direct-storage classification before privilege design.

## 13. Critical gaps before PostgreSQL permission design

1. **No PostgreSQL payment/refund/update/ExternalOperation adapters exist.** The current builder explicitly returns SQLite capabilities; service factories fail closed on non-SQLite backend.
2. **Payment serialization is not portable by copying the SQLite lock-order object.** PostgreSQL needs an explicit same-user lock strategy after Authorization Fence.
3. **Outbox contract is incomplete in the inspected SQLite adapter.** The protocol/DDL and actual adapter surface are not aligned for notifications.
4. **Readiness is SQLite-specific.** It does not collect PG17 catalog, schema, role or ACL evidence.
5. **Legacy direct SQL remains in `commercial_storage.py`.** Handler reachability is not yet complete.
6. **Startup DDL remains on the normal worker path.** G382/G398 blockers are unchanged.
7. **PostgreSQL namespace and role identities remain undecided under G397.**
8. **No disposable PostgreSQL 17 target, golden fixture, restore proof or live integration evidence exists.**

## 14. Required next source-only work

G399-C should complete the caller/reachability inventory:
- all `commercial_storage.py` direct SQL functions imported by `bot.py` and `commercial.py`;
- callback registration and admin-only flows;
- reminder and background worker entry points;
- all scheduler helper SQL and task reminder read/advance operations;
- direct `get_db()` access in services and handlers;
- compatibility-only versus active functions, supported by call-site evidence;
- a per-purpose table/column/action matrix that separates runtime, migration, readiness and recovery identities.

Only after G399-C should a proposed least-privilege manifest be drafted for owner review. No GRANT SQL should be generated from this source map alone.

## 15. Explicit non-actions

No code changed; no PostgreSQL adapter or migration runner implemented; no GRANT SQL; no Neon/PostgreSQL connection or catalog inspection; no database, branch, schema, role or credential created; no DDL/DML, migration, seed, backup or restore; no tests or GitHub Actions run; no production backend/configuration change; no payment enablement, merge, PR or deployment.
