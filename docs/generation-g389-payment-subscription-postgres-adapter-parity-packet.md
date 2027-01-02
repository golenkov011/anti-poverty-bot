# G389 — Payment / ExternalOperation / Subscription PostgreSQL adapter parity packet

Дата: 2026-12-28  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `29469a34bab132a3e71e523b2b9b287243a6446a` (G388)  
Тип работы: documentation-only source/test inventory; без изменения кода, SQL, схемы или БД.

## 1. Executive finding

Payment and subscription behavior already has a substantial SQLite capability/service implementation and focused test coverage. However:
- all five service-local transaction managers explicitly reject PostgreSQL and create only SQLite managers;
- concrete capability classes in `sqlite_payment_capabilities.py` are SQLite-specific;
- no PostgreSQL payment/subscription capability adapter or full PostgreSQL payment integration parity suite is present in the inspected source;
- PostgreSQL session/factory G373 is not yet wired into these service managers.

**Payment and subscription PostgreSQL runtime remains NOT READY / FAIL CLOSED.** This packet does not authorize implementation, DB access, migration, target selection, runtime switch or payments enablement.

## 2. Capability family and SQLite implementation map

| Contract / capability | SQLite implementation | Main responsibility | PostgreSQL status |
|---|---|---|---|
| Authorization Fence | `SQLiteAuthorizationFenceCapability` | fence-first same-user authorization and versioned transitions | Missing |
| Payment scope lock | `SQLitePaymentTransactionCapability` | exact same-user payment lock after authorization fence | Missing |
| Payment intent | `SQLitePaymentIntentCapability` | premium plan proof/create, invoice intent reserve, checkout claim, failed intent | Missing |
| Payment event inbox | `SQLitePaymentEventCapability` | durable Telegram event receipt and event status | Missing |
| Payment settlement | `SQLitePaymentSettlementCapability` | exact confirmed payment, review, subscription/payment/chain settlement | Missing |
| Payment refund | `SQLitePaymentRefundCapability` | refund snapshot, chain candidates, paid→refund_pending, finalization and reconciliation | Missing |
| ExternalOperation repository | `SQLiteExternalOperationRepository` | operation identity/workflow lookup, aliases, audit, claim, transitions, UNKNOWN/review | Missing |
| Subscription update inbox | `SQLiteSubscriptionUpdateInboxCapability` | durable update receipt, duplicate/conflict handling | Missing |
| Subscription update application | `SQLiteSubscriptionUpdateApplicationCapability` | fenced chain lookup, pending updates, apply/review | Missing |
| Subscription cancellation | `SQLiteSubscriptionCancellationCapability` | exact cancellation snapshot and auto-renew state transition | Missing |
| Readiness query | `SQLiteExternalOperationReadinessCapability` | read-only ExternalOperation readiness projection | Missing |

Source: `sqlite_payment_capabilities.py`, backend-neutral protocols in `transaction_uow.py`.

This is a composed capability family. A PostgreSQL manager must not expose a partial set or silently fall back to direct SQL helpers in `commercial_storage.py`.

## 3. Service-level SQLite-only gates

Each service owns a private `_connection_factory()` that rejects `_backend() != "sqlite"`, followed by `_manager() -> create_sqlite_transaction_manager(...)`:

| Service module | Guard | Scope |
|---|---|---|
| `payment_confirmation_service.py` | WP-B3 requires SQLite adapter | durable Telegram receipt, review, settlement, premium plan creation |
| `payment_intent_service.py` | WP-B2 requires SQLite adapter | invoice intent reserve/start/finish and pre-checkout claim |
| `payment_refund_service.py` | refund service requires SQLite adapter | refund reserve, external dispatch lifecycle, finalization and reconciliation |
| `subscription_update_service.py` | WP-B4.2 requires SQLite adapter | subscription update inbox/application and canceled-event reconciliation |
| `subscription_cancellation_service.py` | cancellation service requires SQLite adapter | cancel auto-renew reservation/claim/finalization and recovery |

The correct path is one shared backend-neutral transaction manager with PostgreSQL session/capability composition, not five unrelated ad hoc psycopg connections. Keep SQLite as the existing working backend until the complete PostgreSQL composition is tested.

## 4. Existing test inventory (SQLite-focused)

| Test suite | Test functions | Primary coverage |
|---|---:|---|
| `tests/test_sqlite_payment_capabilities.py` | 23 | payment scope lock, fence ordering, refund capability, exact chain evidence, atomic finalization |
| `tests/test_payment_confirmation_service.py` | 16 | durable receipt, duplicate/conflicting events, first payment, renewal, review, rollback |
| `tests/test_payment_intent_service.py` | 20 | intent reservation, operation lifecycle, pre-checkout, amount/age checks, HMAC key rotation |
| `tests/test_payment_refund_service.py` | 21 | refund atomicity, unknown/no-retry, exact history, concurrency, chain conflicts |
| `tests/test_subscription_update_service.py` | 14 | late/duplicate/conflicting updates, review semantics, T1/T2 recovery |
| `tests/test_subscription_cancellation_service.py` | 25 | stable workflow ID, no retry after unknown, fence, actor identity, chain race, account close |
| `tests/test_external_operation_repository.py` | 15 | identity, aliases, immutable fingerprint, audit and lease contracts |
| `tests/test_external_operation_coordinator.py` | 14 | prepare/claim/run/finish, leases, UNKNOWN and NEEDS_REVIEW transitions |
| `tests/test_payment_event_finalization.py` | 48 | exact payment/entitlement evidence, inbox finalization, duplicate/concurrent admin reconciliation, rollback |

Counts are source inventory, not execution results. Several suites overlap on the same invariants. None of these counts should be represented as PostgreSQL parity coverage.

## 5. Required PostgreSQL parity checklist by domain

### 5.1 Authorization fence and payment scope lock

- [ ] Lock the exact existing Authorization Fence row first.
- [ ] Verify same user ID for fence and payment scope.
- [ ] Lock payment scope row on the same connection/transaction.
- [ ] Reject missing/blocked fence for new external dispatch.
- [ ] Preserve narrow local finalization after provider success where the approved contract allows it.
- [ ] Test two concurrent transactions for one user and two independent users.
- [ ] Verify rowcount/RETURNING and rollback on lock/write failures.

### 5.2 Payment intent lifecycle

- [ ] Atomic reservation of intent + ExternalOperation PREPARED identity.
- [ ] One live invoice/checkout per user according to current lease rules.
- [ ] Provider call occurs only after durable RUNNING state and outside transaction.
- [ ] Unknown provider outcome is never blindly retried or converted to failed.
- [ ] Definitive provider rejection closes the exact intent/operation.
- [ ] Pre-checkout claim is idempotent only for the same query ID.
- [ ] Amount/currency/user/plan/age and operation identity all match exactly.
- [ ] HMAC alias rotation supports retained key versions without storing raw charge IDs in fingerprints.
- [ ] Stale lease cannot finalize another owner's operation.
- [ ] Commit-unknown path reconciles by exact identity, not replay.

### 5.3 Payment event inbox and settlement

- [ ] T1 durably records Telegram receipt before entitlement processing.
- [ ] Identical duplicate event is idempotent; conflicting duplicate never overwrites original receipt.
- [ ] T2 settles only after exact invoice intent and Telegram metadata proof.
- [ ] Payment row, subscription, chain, review and inbox state remain atomic.
- [ ] Blocked/missing fence routes confirmed payment to review and never grants entitlement.
- [ ] Repeated settlement does not duplicate payment or subscription.
- [ ] Late exact event for a refunded charge cannot restore entitlement.
- [ ] Conflicting late event stays in manual review.
- [ ] Renewal event advances the exact chain and expiry.
- [ ] A later renewal does not invalidate a valid earlier receipt where the existing contract permits late reconciliation.
- [ ] Any T2 failure leaves T1 receipt durable and retryable under exact proof.
- [ ] Concurrent finalization has one successful state transition.

### 5.4 ExternalOperation repository and coordinator

- [ ] Immutable operation envelope, canonical identity, fingerprint and workflow ID.
- [ ] HMAC identity aliases cannot be remapped to another operation.
- [ ] Operation prepare is idempotent for exact identity + fingerprint only.
- [ ] Same identity with different fingerprint is a hard conflict.
- [ ] Audit event append is atomic with state transition.
- [ ] Actor identity is stored only as approved hash/reference, never raw personal identifier.
- [ ] CLAIMED lease has exact owner/token/fencing version.
- [ ] Expired CLAIMED may be released only with proof under existing contract.
- [ ] Expired RUNNING becomes UNKNOWN; never auto-redispatch.
- [ ] UNKNOWN/NEEDS_REVIEW transitions preserve exact audit trail.
- [ ] CANCELED events without causal proof do not become SUCCEEDED.
- [ ] Readiness query is read-only and fail-closed.

### 5.5 Refund lifecycle

- [ ] Atomic payment `paid → refund_pending` plus ExternalOperation prepare/reservation.
- [ ] Provider call occurs outside DB transaction only after persisted RUNNING.
- [ ] Direct provider positive `refundStarPayment=True` follows the approved success transition.
- [ ] Provider exception/timeout/cancellation becomes UNKNOWN, never blind retry.
- [ ] Finalization preserves all approved payment/refund/inbox/chain side effects atomically.
- [ ] Failure during finalization rolls back every local side effect.
- [ ] Legacy `refund_pending` without matching ExternalOperation remains manual review; no artificial operation adoption.
- [ ] Exact positive `getStarTransactions` evidence must match original charge ID and receiver user ID.
- [ ] Incomplete or ambiguous history cannot confirm refund.
- [ ] Absence from history is not proof of no refund.
- [ ] A refunded intermediate renewal preserves a newer active entitlement.
- [ ] Unmatched payment uses refund-only workflow and never creates entitlement.
- [ ] Refund and cancellation of the same chain are serialized and cross-block each other while unresolved.

### 5.6 Subscription update inbox/application

- [ ] Telegram update receipt is durable and idempotent.
- [ ] Conflicting duplicate update ID is quarantined without rewriting original receipt.
- [ ] Exact user, invoice payload, original charge, amount, currency, expiry and chain identity are validated.
- [ ] Update application uses fence and same-user payment scope lock.
- [ ] T1 receipt survives T2 failure; retry applies exactly once.
- [ ] Late active update cannot re-enable a review-required chain.
- [ ] Canceled update disables auto-renew only; paid entitlement is preserved.
- [ ] Canceled event without proof our cancellation request caused it moves ambiguous operation to NEEDS_REVIEW.
- [ ] Earlier pending receipt/sequence epoch prevents unsafe new epoch.
- [ ] Concurrent update delivery yields one deterministic transition.

### 5.7 Subscription cancellation

- [ ] Stable workflow ID per subscription chain.
- [ ] Exact chain and paid subscription evidence validated before provider call.
- [ ] Reserve and claim snapshots are equal at every immutable field.
- [ ] RUNNING is durable before Telegram call.
- [ ] Provider call outside transaction and only once.
- [ ] False/exception/cancelled provider result becomes UNKNOWN.
- [ ] No redispatch after stale RUNNING or malformed lease.
- [ ] Finalize auto-renew state atomically with operation SUCCEEDED only after confirmed provider result.
- [ ] If T3 fails, local transaction rolls back and operation becomes NEEDS_REVIEW or remains RUNNING if review write fails; no retry.
- [ ] Chain mutation between T2 and T3 blocks finalization.
- [ ] Account-close actor can complete narrow cancellation with blocked account-close fence; ordinary user cannot bypass it.
- [ ] Refund/cancellation same-chain conflict is serialized.
- [ ] Late canceled event without causal proof remains NEEDS_REVIEW.

## 6. PostgreSQL-specific test harness

Before adapter integration:
- [ ] exact owner-approved disposable PG17 target and schema;
- [ ] explicit host allowlist and test opt-in;
- [ ] one transaction connection shared by fence/payment/external operation capabilities;
- [ ] separate connections for concurrency tests;
- [ ] row-lock tests under READ COMMITTED and the selected isolation level;
- [ ] SQLSTATE mapping for unique violations, serialization failures, deadlocks and connection loss;
- [ ] commit-unknown failure injection; no unsafe retry;
- [ ] verify exact affected-row counts/RETURNING;
- [ ] role test using intended least-privilege runtime credential, not superuser;
- [ ] rollback tests for every multi-table transition;
- [ ] test that provider/Telegram calls occur after DB transaction closure;
- [ ] no real Telegram token/provider calls in database integration tests.

## 7. Implementation order and dependencies

1. Approved exact PG17 disposable target, schema, role and recovery plan (G387 WP-0).
2. Migration runner/readiness/fingerprint/security checks, after separate approval.
3. G373 PostgreSQL session/factory integration into one transaction manager.
4. PostgreSQL Authorization Fence adapter and tests.
5. Payment scope lock + ExternalOperation repository/coordinator.
6. Payment intent and payment inbox/settlement adapters.
7. Subscription update inbox/application and cancellation adapters.
8. Payment refund adapter, reusing the same payment lock and ExternalOperation contracts.
9. Service managers switched to the completed PostgreSQL manager only after all required capabilities exist.
10. Full PostgreSQL 17 integration/concurrency/failure suite.
11. Separate production security, migration, backup and payment readiness review.

Do not implement the five service managers separately before the shared transaction manager and capability set are complete. Do not route a service to PostgreSQL merely because its protocol types are backend-neutral.

## 8. Separate direct SQL paths still outside these capabilities

G384–G386 identified active direct SQL paths in `commercial_storage.py`, including:
- payment review/recovery operator helpers;
- legacy payment and subscription reads;
- subscription-chain cancellation confirmation helpers;
- reminder worker candidate/recheck/advance operations;
- operational queue summary;
- AI terminal settlement `_finish_ai_request`;
- terms and privacy consent reads;
- expense expiry housekeeping.

G389 does not migrate these paths. Each requires a separate capability/caller migration or a distinct, approved operator/worker service boundary. Adding tables to a broad GRANT set is not an acceptable shortcut.

## 9. Approval boundaries

This packet is documentation-only. It does not authorize:
- PostgreSQL adapter implementation;
- target database/schema/role selection;
- Neon inspection or connection;
- DDL/migration runner implementation or execution;
- test execution against Neon or any external database;
- runtime backend switch;
- production grants, payment enablement, merge, PR or deployment.

The existing approvals for G373, G374 and G376 remain limited to their recorded source-only slices. WP-5 payment/subscription adapter implementation remains unapproved.

## 10. Current verdict

| Item | Status |
|---|---|
| Backend-neutral payment/subscription contracts | Present |
| SQLite capability implementations | Present in source |
| SQLite service-level tests | Present in source; not executed in this audit |
| PostgreSQL session/factory foundation | G373 source implementation exists, not integrated into payment managers |
| PostgreSQL payment/subscription adapters | Missing |
| PostgreSQL payment/subscription parity tests | Missing |
| Exact disposable PG17 target | Not approved |
| Payment PostgreSQL readiness | NOT READY / FAIL CLOSED |
| Production payment enablement | Not authorized by this packet |

## 11. Non-actions

- No source code or tests changed.
- No SQL/DDL/migration was created or executed.
- No Neon/PostgreSQL connection was opened.
- No payment, refund, Telegram or subscription API was called.
- No tests or GitHub Actions were run.
- No backend/configuration switch, merge, PR or deployment occurred.
