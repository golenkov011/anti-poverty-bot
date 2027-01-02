# G281 — WP01 capability-composition gap review

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only static interface review; no implementation authorization.

## 1. Reviewed current interfaces

The following files were fetched from the branch:
- `transaction_uow.py` — `2e25c4a1aaa11def71d05e7a495d00e92ca548e1`
- `transaction_manager.py` — `3eac899ac1f0e13f55b5da2c40f6efed86cbd608`
- `sqlite_transaction_session.py` — `356e84320c5a4256ce08023ee4183aed82ed3e31`
- `reminder_repository.py` — `f32e4bdf562262ff705390bd94c5e53ce21717ab`
- `generation_repository.py`, `product_repository.py`, `external_operation_coordinator.py` and `external_operation_repository.py` were also inspected in the same branch fetch. Their complete fingerprints are not repeated here because the retrieval output was truncated; re-fetch before any source edit.

No files were modified during this review.

## 2. Finding C-01 — TransactionManager composition is currently payment-only

Current public manager protocol exposes:
- `payment_unit_of_work(purpose)`, returning `FencedPaymentComposedUnitOfWork`;
- `readiness_unit_of_work()`, returning read-only readiness capability.

The SQLite session capability builder likewise returns either `PaymentCapabilitySet` or `ReadinessQueryCapability`.

There is no current manager-level composition for:
- product/task mutations;
- reminder occurrence claim/authorization/finalization;
- AI authorization/accounting;
- G34 lifecycle transitions.

This is consistent with the narrow WP01-B1 permission and should not be treated as an implementation defect in that bounded package. It is, however, a blocking integration gap for cross-domain use cases. A future adapter cannot safely solve it by opening a second repository UoW or by calling legacy storage helpers that commit independently.

## 3. Finding C-02 — Reminder repository contract does not expose a caller-owned shared UoW

`ReminderQueueRepository` currently exposes independent operations:
- `list_due_occurrences`;
- `claim_occurrence`;
- `authorize_delivery`;
- `mark_delivered`;
- `mark_unknown`;
- `release_confirmed_unsent`.

None accepts a caller-owned UoW/capability or identifies a shared transaction boundary. The interface therefore does not express how the following O246 invariant can be achieved atomically:

1. lock the exact UserAuthorizationFence row and capture its version;
2. validate consent/entitlement/opt-in and exact task/occurrence revision;
3. acquire the single canonical occurrence/provider-effect lease;
4. write the ExternalOperation RUNNING/invocation marker with the same fence snapshot;
5. commit before Telegram I/O.

The current reminder DTOs carry a `fence_version`, and `authorize_delivery` documents serialization against close/revoke, but a version field and a docstring do not establish atomicity across repositories. No concrete adapter or transaction proof was found in the reviewed interface surface.

**Disposition:** block reminder cross-domain wiring until a caller-owned reminder UoW/capability contract is designed and reconciled with O246-02/03. Do not add a second provider-effect journal or independent lease authority.

## 4. Finding C-03 — Manager validates capability shape, not lock order

`DefaultTransactionManager` checks that the backend returns objects satisfying the required runtime-checkable Protocols. It then places those objects on the composed UoW.

The manager does not itself enforce the sequence:
- fence lock first;
- domain lock(s) in approved order;
- operation marker in the same transaction.

This is not necessarily a defect: a transaction manager may own lifecycle while the domain coordinator owns ordered acquisition. But the current interfaces do not provide a complete cross-domain coordinator or machine-checkable lock-order contract. The ordering requirement remains a caller/adaptor proof obligation.

**Disposition:** no claim of global deadlock freedom. Before cross-domain wiring, produce the full resource wait-for graph, identify every reverse acquisition path, and test the approved order with deterministic multi-session barriers.

## 5. Finding C-04 — Payment lock surface is duplicated across capabilities

`PaymentTransactionCapability` exposes `lock_payment_scope(user_id)`. `PaymentExternalOperationCapability` also exposes `lock_payment_scope(user_id)`.

The composed payment UoW exposes both capabilities separately. Static inspection does not establish whether the backend returns the same underlying lock object, whether both calls are intended, or which interface is canonical. Calling both independently could obscure the required single lock acquisition or create redundant acquisition semantics; calling only one leaves the contract unclear.

**Disposition:** resolve before concrete payment adapter/wiring. Prefer one canonical payment-scope lock owner, with ExternalOperation persistence methods relying on the already-held transaction/lock rather than exposing a duplicate lock method. This is a proposed interface clarification, not an approved source change.

## 6. Finding C-05 — Transaction factory failure boundary remains an explicit adapter obligation

In `DefaultTransactionManager._unit_of_work`, the session factory is invoked before the manager's transaction try/finally block. Therefore if a factory partially allocates a resource and then raises before returning a session, the manager has no session reference to close.

This can be a valid contract if session factories are required to clean up their own partial allocations. The current Protocol says it creates a private session but does not explicitly state that failed construction must clean up all resources.

**Disposition:** clarify factory exception safety in the contract before introducing factories that can allocate resources in multiple steps. Do not move cleanup responsibility to an inaccessible manager object.

## 7. Finding C-06 — Product UoW is a separate ownership model

`ProductRepository.unit_of_work(context, write=...)` and related plan/expense/reminder-settings repositories are generation-context-bound contracts. They describe their own UoW factories rather than a capability supplied by the new TransactionManager.

This preserves strong immutable-generation ownership, but it does not yet prove atomicity with UserAuthorizationFence, G34 lifecycle state or ExternalOperation. A future integration must retain the exact `UserDataContext` checks while moving all required writes into one caller-owned transaction.

**Disposition:** no adapter composition or nested UoW. Design a narrowly scoped product capability set and explicit transaction purpose before integration.

## 8. Required design closure before WP01-C2 implementation

1. Define one generic caller-owned transaction composition contract with typed, purpose-bound capability sets for each use case, without exposing raw connections.
2. Define reminder occurrence identity/revision ownership separately from the one canonical ExternalOperation provider lease, and make both accessible within the same transaction.
3. Define how product/task generation context and UserAuthorizationFence are validated under one transaction without allowing stale generation substitution.
4. Clarify payment lock ownership and remove the duplicate lock method from the target interface design.
5. Specify exception safety for session-factory construction.
6. Reconcile AI and G34 capabilities only after O203-06 and G34 O1–O5 decisions are closed.
7. Prove total lock order and later verify it with deterministic multi-session tests.

These are design tasks. Source edits, test authoring/execution, compilation, schema/DDL/migrations, database/Neon operations, Actions, runtime wiring and production changes each remain separately permissioned.

## 9. Verification boundary

This review is static interface inspection only:
- no Python execution or import;
- no tests or compile;
- no SQL, database, Neon or migration operations;
- no Telegram/provider calls;
- no Actions, deployment, merge or PR workflow changes.

It does not establish runtime correctness, SQLite persistence behavior, PostgreSQL/Neon parity, concurrency safety, or production readiness.
