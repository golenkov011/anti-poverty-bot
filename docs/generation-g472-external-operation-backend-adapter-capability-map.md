# G472 — ExternalOperation backend adapter and capability map

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline HEAD: 1a9cda23b583cc40ace999fa060beb2808fe4dbc
Review type: read-only implementation mapping.
Scope: distinguish the existing SQLite PAYMENT-only adapter from the generic ExternalOperation repository Protocol and PostgreSQL DDL artifact. No code, tests, SQL, schema, database, Actions, provider, Telegram, merge or deployment changes.

## 1. Executive conclusion

The phrase “there is no ExternalOperation adapter” is too broad. A concrete SQLite adapter does exist: SQLiteExternalOperationRepository in sqlite_payment_capabilities.py. It is intentionally PAYMENT-only, shares the caller's SQLite connection and lock-order tracker, and requires the PaymentTransactionCapability to have locked the same user first.

It is not a generic ExternalOperationRepository implementation and cannot serve reminder dispatch without violating its payment-only boundary. It does not expose all methods of ExternalOperationUnitOfWork, and the PostgreSQL source tree has no corresponding concrete ExternalOperation adapter/capability builder.

The precise current state:
- SQLite: concrete PAYMENT-only ExternalOperation capability exists and is used by payment/refund UoWs; no PRODUCT/OPERATIONAL/reminder-capable generic adapter.
- PostgreSQL: G395 generic DDL and structural test artifact exist, but no concrete PostgreSQL ExternalOperation repository/capability builder was found in the active branch.
- Shared: generic repository/UoW Protocol and coordinator exist, but they are not backed by a cross-domain persistence adapter.
- Reminder: cannot reuse SQLite PAYMENT adapter. It requires a separate narrow reminder capability and lock-order composition, while reusing the domain state machine/coordinator methods.

## 2. Concrete SQLite PAYMENT adapter

Source: sqlite_payment_capabilities.py, blob 453051a722053ef47c912ca121c6153322699671.
Class: SQLiteExternalOperationRepository, lines 2815–3285.

The class docstring explicitly describes it as a “Payment-only ExternalOperation capability bound to the caller's connection”.

### 2.1 Enforced boundaries

- Every operation is tied to the caller's active SQLite transaction.
- _require_payment_lock(user_id) requires the existing shared lock-order tracker to show that PaymentTransactionCapability locked this same user.
- _read() rejects any record whose domain is not PAYMENT.
- Alias registration and operation preparation require PAYMENT domain and exact matching user/provider/operation type.
- State transitions use expected status, lease token and fencing version; update rowcount must equal one.
- Audit events are validated against the exact PAYMENT operation transition and appended on the same connection.
- The class does not own connection creation, transaction begin/commit, schema migration or general UoW lifecycle.

### 2.2 Methods actually implemented

- get_operation
- get_operation_by_workflow
- get_operation_by_identity
- register_identity_aliases
- insert_operation_if_absent
- claim_operation
- transition_operation
- release_expired_claimed_operation
- expire_running_operation
- mark_operation_needs_review
- reconcile_unknown

Internal helpers handle row decoding, identity alias insertion, audit validation and append-only audit persistence.

### 2.3 Protocol methods not exposed by this concrete class

The generic ExternalOperationUnitOfWork Protocol additionally declares:
- lock_product_context
- insert_operation
- append_audit_event
- enqueue_notification
- list_due_operations
- list_unresolved_operations

The SQLite PAYMENT class intentionally does not implement these broader methods. Some are deliberately outside the Payment capability's approved surface; do not widen it to make it look generic.

### 2.4 Wiring

sqlite_capability_builder() returns this adapter only inside PAYMENT-purpose PaymentCapabilitySet and REFUND-purpose PaymentRefundCapabilitySet. The same UoW also exposes AuthorizationFence and PaymentTransactionCapability. The fence is acquired before the payment lock, and the adapter itself acquires no lock authority.

SQLiteExternalOperationReadinessCapability is a different, read-only capability. It checks schema catalog/ledger state; it is not the repository adapter and does not run migrations.

Relevant source:
- sqlite_payment_capabilities.py blob 453051a722053ef47c912ca121c6153322699671
- transaction_uow.py blob 3a3e417fcc79e1b6a903679839a2e17c51df3426
- transaction_manager.py blob ef934fd8fc6e466353b9788d2d3de1381ff8b031
- sqlite_transaction_session.py blob 769bae2b7c0806917f346b78f807817c8a8647fc

## 3. PostgreSQL state

The active branch includes G395's PostgreSQL 17 schema DDL, manifest and static structural tests. Those artifacts define storage structure, not a runtime adapter.

PostgresTransactionSession is generic over an injected CapabilityBuilder. It validates capability shapes for USER_DATA, PAYMENT, REFUND, inbox, subscription and readiness purposes. It does not itself implement SQL operations for ExternalOperation. No PostgreSQL ExternalOperation repository class or production capability builder was found in the active source tree.

This is not evidence that a database lacks the schema. No live PostgreSQL/Neon target was inspected.

## 4. Consequences for reminder architecture

The existing SQLite PAYMENT adapter must not be reused or relabelled:
- it rejects non-PAYMENT operations;
- its required lock authority is a payment lock, not a reminder occurrence lock;
- the payment UoW exposes payment-specific capabilities that a reminder worker must not receive;
- it does not implement the generic repository interface or operational notification queue.

G469 remains unchanged:
- reminder occurrence record owns event identity, schedule/revision and source association;
- ExternalOperation owns CLAIMED/RUNNING, lease/fencing, Telegram result, UNKNOWN/NEEDS_REVIEW and recovery;
- provider I/O occurs after the durable RUNNING transaction commits;
- UNKNOWN is never automatically resent.

The narrow implementation target should therefore be a ReminderExternalOperationCapability (or equivalent minimal Protocol) that exposes only the state-transition/read operations needed by the reminder UoW, backed by the canonical ExternalOperation tables and shared coordinator logic. Do not copy the SQLite PAYMENT adapter and do not widen PaymentExternalOperationCapability.

## 5. Next exact read-only mapping tasks

Before implementation approval:
1. Map each reminder-required coordinator method to the existing generic repository Protocol and identify the minimal reminder-facing subset.
2. Map each SQL statement in the SQLite PAYMENT adapter to reusable SQL/row-mapping helpers versus payment-only lock checks.
3. Map PostgreSQL G395 column types to the same domain row codec requirements; identify timestamp/UUID normalization and compare-and-swap semantics without authoring SQL.
4. Compare SQLite and PostgreSQL lock/transaction semantics for fence-first reminder dispatch.
5. Produce one minimal source-change file map and test matrix, then request approval for exact source/test-only scope. DDL execution, live DB access, migration runner, Actions, worker activation and deployment remain separately gated.

Ponytail constraint: reuse the existing domain state machine and coordinator; do not create another journal, state machine, broad repository framework or payment-to-reminder adapter inheritance hierarchy.

## 6. Non-actions

No application source, tests, SQL, schema or migration files were changed. No tests or static checks were executed. No database or Neon project was opened. No Telegram/provider call, Actions run, merge or deployment occurred.

Conclusion: a useful SQLite PAYMENT-only persistence slice already exists. The remaining gap is not “zero adapter code”; it is the missing generic/operational capability and PostgreSQL runtime adapter, plus the reminder-specific fence-first transaction composition.
