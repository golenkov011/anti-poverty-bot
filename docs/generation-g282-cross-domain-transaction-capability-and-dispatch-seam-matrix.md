# G282 — Cross-domain transaction capability and dispatch seam matrix

## Scope and evidence boundary

This is a documentation-only static review of the current branch:

- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Reviewed branch HEAD: `bd21d4e3eeb4d489819f8f084423f20eba385548`
- Review date: 2026-12-24

No source code, tests, schema, migrations, database, Neon, GitHub Actions, Telegram/provider calls, deployment, merge, or PR workflow was changed or executed.

This review records interface-level facts and architectural gaps. Protocol declarations do not prove that a concrete adapter exists, is wired into runtime, or provides cross-process atomicity. No runtime, concurrency, PostgreSQL, or SQLite test result is claimed.

## Source fingerprints inspected

| File | Blob SHA | Relevant evidence |
|---|---|---|
| `transaction_uow.py` | `2e25c4a1aaa11def71d05e7a495d00e92ca548e1` | Payment-only fenced composition, readiness composition, capability protocols |
| `transaction_manager.py` | `3eac899ac1f0e13f55b5da2c40f6efed86cbd608` | One session/transaction lifecycle; payment and readiness entry points |
| `user_authorization_fence.py` | `c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a` | Pure per-user fence model |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | Reminder occurrence, lease, authorization, delivery protocol |
| `external_operation_repository.py` | `867adee80fe546f68f925e91ed4a977c47937eb0` | General ExternalOperation UoW and repository protocols |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` | Caller-owned `*_in` operations and standalone repository-owned operations |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | Generation-context-bound product, plan/task and reminder-settings UoWs |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` | Separate generation lifecycle UoW |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` | Legacy payment, task, reminder, AI, consent and deletion storage functions |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | Provider request and cost helper functions |
| `sqlite_transaction_session.py` | `356e84320c5a4256ce08023ee4183aed82ed3e31` | SQLite session adapter accepts payment/readiness capability builder only |

## Capability ownership matrix

| Domain / responsibility | Current contract or entry point | Transaction ownership expressed today | Fence / ExternalOperation composition |
|---|---|---|---|
| Payments | `PaymentComposedUnitOfWork`, `FencedPaymentComposedUnitOfWork` | `TransactionManager.payment_unit_of_work()` owns one transaction | Fence + payment + restricted ExternalOperation capability are composed |
| ExternalOperation general | `ExternalOperationRepository.unit_of_work()` and `ExternalOperationUnitOfWork` | Repository-owned UoW; coordinator also has caller-owned `*_in` methods | Supports operation/audit/outbox in one operation UoW; fence is not a member of this protocol |
| Reminders | `ReminderQueueRepository` | Independent method calls; no UoW/context-manager method is declared | No interface-level guarantee that fence + occurrence + ExternalOperation invocation marker share one transaction |
| Product / task / plan | `ProductRepository.unit_of_work(context)`, `ProductPlanRepository.unit_of_work(context)` | Separate generation-context-bound UoWs | Product/task interfaces do not compose the user fence or ExternalOperation capability |
| Generation lifecycle | `GenerationRepository.unit_of_work()` | Separate generation UoW with generation row lock and lifecycle CAS | No explicit shared composition with UserAuthorizationFence and ExternalOperation |
| AI accounting / consent | Legacy functions in `commercial_storage.py`; provider call in `ai_assistant.py` | Legacy storage functions; no AI UoW protocol in the current Python source inventory | No current TransactionManager composition for fence + AI reservation/accounting + ExternalOperation |
| Readiness | `ReadinessComposedUnitOfWork` | `TransactionManager.readiness_unit_of_work()` owns read-only transaction | Deliberately excludes write and domain capabilities |

## Findings

### F282-01 — TransactionManager is still payment/readiness-only

`TransactionPurpose` contains PREPARE, CLAIM, FINALIZE, RECONCILE and READINESS. The manager exposes only `payment_unit_of_work()` and `readiness_unit_of_work()`. The payment capability set contains authorization fence, payment, and payment ExternalOperation capabilities.

There is no manager entry point or capability set for reminder dispatch, product/task lifecycle, generation lifecycle, or AI accounting. The SQLite session adapter mirrors this boundary: its builder returns either `PaymentCapabilitySet` or a read-only readiness capability.

**Consequence:** WP01-A/B1/C1 establish a transaction lifecycle seam for payment and readiness; they do not yet provide the cross-domain transaction seam required by O246 for reminders or by the AI revoke/dispatch design.

### F282-02 — UserAuthorizationFence is structurally constrained to payment UoW

`FencedPaymentComposedUnitOfWork` exposes the fence capability, and `validate_payment_authorization_fence_purpose()` delegates to payment-purpose validation. The manager obtains the fence through `session.payment_capabilities()`.

The fence protocol itself is domain-neutral in meaning, but its current composition and purpose validator are payment-specific. No corresponding fenced reminder, AI, product, or generation UoW is declared.

**Consequence:** The current type structure does not yet express the approved per-user fence as a common authorization boundary across all dispatching domains. This is a composition gap, not evidence that the pure fence model is incorrect.

### F282-03 — ReminderQueueRepository cannot express the required atomic seam

`ReminderQueueRepository` declares separate operations:

- `list_due_occurrences()`
- `claim_occurrence()`
- `authorize_delivery()`
- `mark_delivered()`
- `mark_unknown()`
- `release_confirmed_unsent()`

It does not declare `unit_of_work()`, a caller-owned transaction handle, or an `*_in(uow, ...)` form. `ReminderDeliveryAuthorization` carries a fence version and the protocol says close/revoke must serialize against authorization, but the interface does not expose the fence row lock or an ExternalOperation marker write in that same transaction.

**Consequence:** The protocol alone cannot demonstrate the O246-04 atomic sequence: lock/check current user fence, validate occurrence/lease/task/consent/entitlement, and write the ExternalOperation RUNNING/invocation marker in one transaction, then commit before Telegram I/O.

A future adapter could implement hidden shared transaction behavior, but that cannot be inferred from this protocol and must not be assumed.

### F282-04 — ExternalOperation has caller-owned seams, but not a reminder/fence composition

`ExternalOperationCoordinator` provides methods such as `prepare_in()`, `claim_in()`, `mark_running_in()`, and `finish_in()` that operate on a caller-supplied UoW. Its convenience methods open `ExternalOperationRepository.unit_of_work()` themselves.

The general `ExternalOperationUnitOfWork` includes product-context locking, payment-scope locking, operation state, audit, notification outbox, and recovery scans. The payment-specific capability intentionally narrows this surface and excludes product locking and operational notification/queue methods.

The coordinator's scope-lock helper selects a product-generation lock for PRODUCT and scoped OPERATIONAL operations, or a payment lock for PAYMENT. It does not acquire `UserAuthorizationFence`; callers must provide and order that separately if required.

**Consequence:** The `*_in` methods are a useful seam for future composition, but current contracts do not prove a single transaction containing reminder occurrence state, user fence validation, and ExternalOperation invocation marker. Calling the convenience methods from a reminder transaction would risk opening a separate UoW and must not be treated as atomic composition.

### F282-05 — Product/task UoWs remain generation-context-bound and separate

`ProductUnitOfWork` is bound to an immutable `UserDataContext` and includes diagnostic finalization, task completion/rescheduling, and schedule-event operations. `ProductPlanUnitOfWork` separately covers plan queries and task/reminder settings. The protocols require adapters not to open a second connection or commit independently within their own UoW.

These protocols do not expose `AuthorizationFenceCapability` or an ExternalOperation capability. `finalize_diagnostic()` describes atomic persistence of profile, snapshot, plan, tasks, reminders and progress, but does not describe dispatch authorization or a Telegram invocation marker.

**Consequence:** Generation-scoped product atomicity and cross-domain dispatch authorization are distinct boundaries. A product transaction cannot be presumed to satisfy the O246 fence/ExternalOperation sequence.

### F282-06 — Generation lifecycle is another separate transaction owner

`GenerationRepository` declares its own UoW, generation lock, state CAS, and generation-operation records. No current manager composition combines it with the per-user fence and ExternalOperation. This leaves the approved close/revoke ordering dependent on future orchestration and adapter work.

### F282-07 — AI remains outside the new transaction composition

The current source inventory contains no dedicated AI repository/UoW protocol. AI provider request helpers are in `ai_assistant.py`; AI consent, reservation, settlement, quota, reconciliation and deletion functions remain in `commercial_storage.py`.

This is consistent with the earlier bounded audits G264/G281: the new TransactionManager does not yet compose AI authorization/accounting with the fence and ExternalOperation. This review does not claim that every legacy AI function is currently reached by a production caller.

### F282-08 — Duplicate payment lock declaration remains unresolved

Both `PaymentTransactionCapability` and `PaymentExternalOperationCapability` declare `lock_payment_scope(user_id)`. The manager exposes both capabilities at once. The type structure does not identify a single canonical lock owner or define whether the second declaration is an alias, a shared implementation, or an independent acquisition.

**Consequence:** Keep this as an explicit interface clarification item. Do not remove or move the method without a separate source-change approval and a caller/adapter impact review.

### F282-09 — Global lock order is not enforced by the manager

The fence protocol documentation says the caller must acquire the fence before any domain lock. The transaction manager checks runtime protocol shape, not lock acquisition order. The SQLite session adapter supplies capabilities but does not observe or enforce the order in which callers invoke their methods.

**Consequence:** A global lock order remains a proof obligation for the future orchestrator and concrete adapters. The presence of the fence capability is not itself proof of deadlock freedom or correct precedence.

### F282-10 — Factory allocation failure remains a separate lifecycle contract

In `DefaultTransactionManager._unit_of_work()`, the session factory is invoked before the manager's try/finally block. Therefore, if a factory allocates a resource and then raises before returning a session, manager cleanup cannot run. The factory must clean up any partial allocation itself; this responsibility is not expressed as a formal protocol guarantee.

This is a narrow lifecycle contract clarification, not a confirmed leak in the current SQLite factory. The SQLite factory's current sequence obtains one connection, validates it, and returns a session; if it rejects a non-idle connection it attempts to close it.

## Required future seam — acceptance criteria, not implementation authorization

Before claiming the O246 reminder dispatch design is implemented, a future design and separately approved implementation must demonstrate all of the following:

1. One caller-owned transaction contains the user fence lock/snapshot, reminder occurrence and lease checks, task/generation/consent/entitlement checks, and the ExternalOperation invocation marker.
2. The fence is acquired before every domain lock according to one documented global lock order.
3. The transaction commits before Telegram/provider network I/O; no network call occurs while a database transaction is held.
4. Close/revoke and dispatch serialize on the same durable per-user fence. If close/revoke commits first, no new invocation marker can be committed. If the invocation marker commits first, the operation remains potentially in flight and is reconciled without blind resend.
5. The ExternalOperation lease/fencing authority is canonical; a reminder-domain lease may not create a second independent lease authority unless an exact shared token/version or fixed acquisition order is proven.
6. Ambiguous Telegram outcomes become UNKNOWN/NEEDS_REVIEW and are not automatically resent.
7. Product/task generation context remains exact and immutable; it is not silently replaced by a newly active generation.
8. Adapter-specific atomicity and concurrency evidence is supplied separately for SQLite and PostgreSQL/Neon where both are intended to be supported.

These are design acceptance criteria only. This document does not authorize implementation, test authoring/execution, schema changes, database operations, or production changes.

## Recommended next documentation step

Create a narrow owner-decision packet for the canonical cross-domain UoW boundary: whether one generalized transaction manager will compose payment, reminder, product/task, generation, and AI capabilities by purpose, or whether separate domain managers will share a lower-level transaction/session coordinator. The packet must preserve O246's single-transaction invariant and O203's lock-order constraints, and must explicitly resolve the duplicate payment-lock ownership and factory partial-allocation contract.

No source or test change should be made until that composition decision, the open G34 decisions, O203-06 quota semantics, and the relevant legal/retention gates are resolved.
