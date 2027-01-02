# G158 — P1 persistent adapter, schema and transaction implementation specification

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: design specification only; no source, schema, migration, test or database changes.

## 1. Purpose

This packet translates the approved P0 contracts into a concrete P1 implementation target for SQLite and PostgreSQL. It covers durable ExternalOperation persistence, versioned identity aliases, audit, atomic payment composition, read-only readiness and backend parity.

It does not authorize implementation, DDL, migration creation or execution, test changes or execution, Neon inspection, Telegram calls, production changes, deployment, merge or PR workflow changes.

## 2. Physical schema target

Use a versioned additive migration owned by the ExternalOperation bounded context. Do not append these DDL statements to init_commercial_db() or another request-startup initializer.

### 2.1 external_operations

Required logical columns:

| Column | Type intent | Constraint / meaning |
|---|---|---|
| operation_id | UUID | primary key |
| domain | bounded text | PRODUCT / PAYMENT / OPERATIONAL |
| operation_type | bounded text | canonical non-empty code |
| provider | bounded text | canonical non-empty provider code |
| user_id | nullable integer | required for PRODUCT and PAYMENT |
| generation_id | nullable UUID/text | required for PRODUCT; forbidden for PAYMENT |
| fingerprint | bounded canonical bytes/text | versioned safe fingerprint only |
| fingerprint_schema_version | positive integer | immutable fingerprint version |
| workflow_id | nullable UUID | correlation only; never identity |
| status | bounded text | P0 state-machine value |
| attempt_count | non-negative integer | increments on accepted claim |
| fencing_version | non-negative integer | increments on every claim |
| lease_owner | nullable bounded text | present only for CLAIMED/RUNNING |
| lease_token | nullable UUID | present only for CLAIMED/RUNNING |
| lease_expires_at | nullable timestamp | present only for CLAIMED/RUNNING |
| created_at / updated_at | UTC timestamp semantics | required |
| completed_at | nullable timestamp | only for SUCCEEDED |

Required checks:
- PAYMENT requires user_id and a versioned external-reference alias; generation_id is NULL.
- PRODUCT requires user_id and generation_id.
- OPERATIONAL user_id and generation_id are both NULL or both present.
- CLAIMED/RUNNING require all lease fields; all other states clear all lease fields.
- SUCCEEDED requires completed_at; all other states have completed_at NULL.
- attempt_count and fencing_version are non-negative.
- Never store secrets, raw provider charge IDs, Telegram payloads, financial answers, chat content or free-form provider responses in fingerprints.

Simple nullability and status invariants should be database CHECK constraints as well as application validation. Canonical fingerprint and domain validation also remain enforced at the application boundary.

### 2.2 external_operation_identity_aliases

Required logical columns:
- alias_id primary key;
- operation_id foreign key;
- domain, user_id, provider, operation_type;
- external_reference_hash;
- reference_algorithm_version;
- reference_key_version;
- created_at;
- retired_at nullable, only if a future approved rotation policy requires retirement.

Unique key:
(domain, user_id, provider, operation_type, reference_algorithm_version, reference_key_version, external_reference_hash).

Rules:
- An alias identifies exactly one operation for its lifetime.
- Never update an alias to point to another operation.
- Alias insertion and operation insertion/lookup share one transaction.
- Key rotation creates a new alias for the same operation; it does not rewrite old aliases.
- Lookup calculates candidate aliases using every still-valid configured key version. All matches must resolve to one operation; multiple operation IDs means fail closed.
- Do not retire old aliases until retention and key-rotation policy is approved and overlap lookup is verified.
- Sort candidate aliases deterministically before insertion to reduce cross-worker deadlocks.

### 2.3 external_operation_audit_events

Required columns:
- event_id UUID primary key;
- operation_id foreign key;
- domain;
- action_code;
- prior_status nullable;
- resulting_status;
- actor_ref_hash nullable;
- evidence_ref_hash nullable;
- created_at.

Rules:
- Append-only during an approved retention window; ordinary repository capabilities expose no UPDATE or DELETE.
- Each accepted state transition and first operation creation has an audit event.
- State mutation and audit append are one transaction. Audit insertion failure rolls back the state change.
- Duplicate event_id with identical content is idempotent; same ID with different content is an integrity conflict.
- No raw user identifier, Telegram charge ID, provider response, token or sensitive payload in audit fields.
- Retention duration and deletion exceptions remain blocked on G34/O-113 legal-owner decisions. Do not assume indefinite retention.

### 2.4 external_operation_notifications

Generic outbox columns:
- notification_id UUID primary key;
- operation_id foreign key;
- notification_kind;
- recipient_ref_hash;
- template_key;
- created_at;
- delivered_at nullable;
- delivery_unknown boolean.

Unique key: (operation_id, notification_kind).

Rules:
- Outbox insertion is atomic with the operation transition requiring notification.
- Delivery happens after commit and outside the database transaction.
- Uncertain delivery must be reconciled; do not blindly duplicate user notifications.
- PAYMENT capability must not expose broad operational notification/outbox methods.
- Recipient references remain pseudonymous; Telegram recipient data is resolved only at delivery boundary.

### 2.5 Migration/readiness metadata

A separate migration ledger records migration_key, immutable checksum, bounded schema context, expected schema version, applied timestamp, opaque receipt identifier and execution state.

Do not store connection strings, credentials or raw exception text in readiness receipts. READY requires every expected table, index, constraint and version marker to match the declared contract.

## 3. Transaction manager and capability construction

### 3.1 Connection ownership

One UoW owns exactly one connection from entry through commit/rollback. The raw connection is never returned to application handlers. Repository capabilities are bound to that connection and invalidated when the UoW exits.

Clean exit commits once. Any exception, failed invariant, rowcount mismatch, audit or outbox failure rolls back once. No repository method commits independently or opens another connection.

Existing high-level functions in commercial_storage.py that call get_db() and commit internally must not be called from inside this UoW. Payment logic needed inside the composed transaction must be implemented as connection-accepting repository methods under a separately approved source scope.

### 3.2 Purpose matrix

| Purpose | Write | Capability |
|---|---:|---|
| PREPARE | yes | payment repository + restricted ExternalOperation prepare/alias operations |
| CLAIM | yes | payment lock + ExternalOperation claim |
| FINALIZE | yes | payment finalization + ExternalOperation transition/audit |
| RECONCILE | yes | exact payment evidence + ExternalOperation evidence-based reconciliation |
| READINESS | no | read-only schema/readiness projection only |

Reject invalid purpose/write combinations before opening a connection. READINESS exposes no insert/update/delete/DDL methods. No generic unrestricted UoW is exposed to payment handlers.

### 3.3 Mandatory lock order

For PAYMENT write transactions:

1. Acquire the per-user payment mutex row in payment_user_locks.
2. Lock or resolve the exact payment intent/payment/subscription rows needed, in a documented deterministic order.
3. Resolve and lock the exact ExternalOperation row, if present.
4. Insert/check identity aliases in deterministic sorted order.
5. Append audit/outbox records as final writes.
6. Commit once.

No PAYMENT flow acquires a product generation lock. No network request is performed while a DB transaction is open.

The ordering between payment rows and ExternalOperation rows must be identical across prepare, claim, finalization, refund and cancellation workflows. If a workflow requires another order, redesign it before implementation.

For PRODUCT operations, use product generation lock first, then operation row, aliases, audit/outbox. Never mix PRODUCT and PAYMENT lock domains.

## 4. Atomic repository operations

### 4.1 Prepare-or-get
- Resolve all candidate HMAC aliases.
- If aliases identify an existing operation, verify immutable fingerprint, domain/scope and workflow correlation.
- Same identity + same fingerprint returns existing record without duplicate creation audit.
- Same identity + different fingerprint fails closed.
- If no alias exists, insert operation, aliases and creation audit in one transaction.
- Concurrent insert race is resolved by unique constraints and a bounded lookup retry. Never create a second logical operation.

### 4.2 Claim
- Lock exact operation row or CAS using operation_id + expected status + expected fencing_version.
- Only PREPARED or RETRYABLE_FAILURE can be claimed, per P0 state machine.
- Increment attempt_count and fencing_version; generate a new lease token; persist owner and expiry.
- Append audit in the same transaction.
- Require exactly one affected row. Zero or multiple rows is conflict, not success.
- Claim does not prove provider invocation began. Worker persists CLAIMED -> RUNNING immediately before invoking provider.

### 4.3 RUNNING and terminal transition
- Match operation_id + CLAIMED + exact lease_token + exact fencing_version.
- Persist RUNNING and audit atomically before provider invocation.
- Terminal transitions match current status, lease token and fence.
- Clear lease fields on every transition out of a leased state.
- Set completed_at only for SUCCEEDED.
- A stale worker cannot mutate after a newer fence is issued.

### 4.4 Expiry and recovery
- Expired CLAIMED may return to retryable state only with trusted durable proof that provider invocation did not begin for that exact operation, lease token and fence.
- Expired RUNNING becomes UNKNOWN; never automatically retry.
- UNKNOWN and NEEDS_REVIEW are excluded from normal due-operation scans.
- UNKNOWN moves only through a trusted provider-history verifier and evidence-bearing reconciliation.
- Inconclusive, incomplete or non-authoritative history remains UNKNOWN/NEEDS_REVIEW.
- Provider timeout or lost response is neither proof of failure nor proof that provider never accepted the operation.

## 5. Trusted evidence boundaries

P0 private factory functions are not a security boundary in Python. P1 must introduce explicit services.

### 5.1 Provider history verifier
- Accepts a narrow query for one exact operation.
- Calls provider outside the DB transaction.
- Verifies provider identity, exact reference, operation type, relevant amount/recipient semantics where defined, pagination completeness and authoritative terminal outcome.
- Returns verifier-issued evidence only after every check passes.
- Does not expose a generic evidence-issuance method to handlers.
- Stores only pseudonymous evidence reference/hash and bounded outcome metadata.

### 5.2 Claim-not-started proof issuer
- Issues proof only from durable worker invocation records showing provider call was not started for the exact operation, lease token and fencing version.
- Distinguishes worker never entering provider-call boundary from provider call started but response lost.
- Proof issuance is idempotent and bound to exact operation/lease/fence tuple.
- Handler-supplied boolean or in-memory assertion is never sufficient.

These services are separate from persistence. Their evidence is passed into a transaction that rechecks exact current status/fence before applying the transition.

## 6. SQLite/PostgreSQL parity

### SQLite
- Use explicit write transaction semantics appropriate to deployed SQLite; use BEGIN IMMEDIATE for lock-sensitive write UoWs where required.
- Enforce foreign keys on every connection.
- All repository methods use the UoW connection; prohibit hidden get_db() calls.
- Unique constraints are the final arbiter for concurrent identity aliases.
- Test rollback of operation, alias, audit and outbox together.

### PostgreSQL
- Use one transaction and row-level locks for exact records.
- Use unique constraints for identity aliases and operation idempotency.
- Use deterministic lock ordering and exact CAS predicates.
- Use direct connections for schema migrations; normal application traffic follows existing configured connection strategy. This design does not change Neon connection configuration.
- Migration code must not rely on session state incompatible with transaction pooling.

### Cross-backend parity
- Identical state machine and acceptance outcomes on both adapters.
- Compare persisted rows, aliases, audit and outbox, not only return values.
- Test two concurrent workers, stale lease owner, alias collision, audit failure, outbox failure, crash/restart and evidence reconciliation.
- Fake-only tests do not establish parity.

## 7. P1 implementation sequence

1. P1-A — trusted boundaries: provider-history verifier and durable claim-not-started proof issuer.
2. P1-B — schema/migration package: versioned DDL, constraints, indexes, checksum/receipt and recovery plan.
3. P1-C — SQLite adapter: one-connection UoW, payment lock, repository SQL, audit and outbox.
4. P1-D — PostgreSQL adapter: equivalent semantics and lock order.
5. P1-E — payment capability: exact connection-accepting payment repository methods composed with ExternalOperation.
6. P1-F — real-adapter tests: concurrency, fencing, rollback, crash/restart and parity.
7. P1-G — readiness and release evidence: read-only version/constraint/index checks, migration receipts, unresolved-operation scan and owner/legal approvals.
8. Only after these gates close may a separate payment workflow integration packet authorize wiring refunds and cancellation to the canonical coordinator.

## 8. Acceptance gates

P1 is not complete until all are evidenced:

- P1-01 One connection per UoW; no hidden connection opens.
- P1-02 Exactly one commit on clean exit; rollback on any failed invariant.
- P1-03 Payment and ExternalOperation writes are atomic.
- P1-04 Unique identity aliases survive concurrent prepare and HMAC key rotation.
- P1-05 Fingerprint mismatch cannot reuse existing operation.
- P1-06 Claim increments fence and stale worker cannot mutate.
- P1-07 CLAIMED release requires durable not-started proof.
- P1-08 RUNNING expiry becomes UNKNOWN and is never auto-retried.
- P1-09 Audit append failure rolls back state change.
- P1-10 Outbox uniqueness and failure behavior are atomic/idempotent.
- P1-11 Evidence verifier rejects incomplete, wrong-reference and inconclusive history.
- P1-12 SQLite and PostgreSQL produce equivalent persisted outcomes.
- P1-13 Readiness has no mutation/DDL capability and READY requires exact version plus all components.
- P1-14 Migration is versioned, checksummed, recoverable and not run at application startup.
- P1-15 Retention/deletion rules are approved before audit retention is implemented.
- P1-16 Telegram amount sign/representation and recurring-chain reference semantics are verified from authoritative provider behavior before those fields participate in payment fingerprints or matching.

## 9. Unresolved owner/legal/provider gates

- G34 lifecycle/state-machine approval remains pending.
- O-113-01..10 legal/retention decisions remain pending.
- Audit retention period and deletion exceptions are not approved.
- Refund amount sign/representation must not be guessed.
- Initial charge ID semantics for recurring chain cancellation must be verified before canonical identity integration.
- This document does not approve any real payment, migration, production use or readiness claim.

## 10. Current status

- P0 pure contracts and in-memory tests: present; latest authorized local run recorded 64 passed.
- P1 design specification: this document.
- Concrete adapters, migration files, schema and TransactionManager implementation: not implemented.
- Trusted evidence issuers: not implemented.
- SQLite/PostgreSQL integration and parity tests: not run.
- Production/payment readiness: NOT ESTABLISHED.
