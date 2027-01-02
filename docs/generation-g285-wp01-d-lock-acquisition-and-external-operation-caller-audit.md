# G285 — WP01-D lock acquisition and ExternalOperation caller audit

## Status and scope

- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Baseline HEAD: `fdd3831a2600867fa679db36124d140c79c977f5` (G284)
- Date: 2026-12-24
- Scope: documentation-only static review of current contracts, lock-acquisition seams, coordinator transaction wrappers, and bounded runtime call-site references.
- No source, tests, schema, migrations, database, Neon, GitHub Actions, Telegram/provider calls, deployment, merge, or PR workflow changes were made.

G284 incorporates the owner's approval of O282-01..O282-05. This audit tests the current source shape against those approved directions; it does not change or reinterpret the decisions.

## 1. Executive findings

1. **The payment lock has two declared owners in the current contracts.** `PaymentTransactionCapability` and `PaymentExternalOperationCapability` both declare `lock_payment_scope(user_id)`. The external-operation protocol also declares it. This conflicts with approved O282-02, under which `PaymentTransactionCapability` is the sole owner.
2. **ExternalOperationCoordinator still acquires domain locks itself.** Its shared `_lock_scope()` invokes `lock_payment_scope()` for PAYMENT and `lock_product_context()` for PRODUCT and generation-scoped OPERATIONAL operations. Caller-owned `*_in` methods still invoke this helper. Therefore, simply passing the current coordinator a manager-owned UoW does not yet satisfy the approved ownership model.
3. **Standalone coordinator methods open their own repository UoW.** `prepare`, `claim`, `mark_running`, `finish`, `expire_lease`, and `reconcile` enter `self._repository.unit_of_work(write=True)`. Calling these from a manager-owned transaction would create an independent transaction boundary unless the caller-owned `*_in` seam is used.
4. **Caller-owned seams exist, but they are not yet lock-neutral.** `prepare_in`, `claim_in`, `mark_running_in`, `finish_in`, `expire_claimed_in`, `expire_running_in`, and `reconcile_in` accept a UoW, but their relevant paths call `_lock_scope()`. For a payment composition, this preserves the duplicate payment-lock ownership. For PRODUCT, it requires a broader operation UoW with a generation-context lock, not the current narrow payment UoW.
5. **The current TransactionManager composition is payment/readiness only.** `DefaultTransactionManager` builds a payment UoW containing AuthorizationFence, Payment, and PaymentExternalOperation capabilities, plus a separate read-only readiness UoW. It does not expose reminder, product/task, generation, AI, or generic operational compositions.
6. **Reminder, Product, and Generation remain separate repository contracts.** Reminder has its own occurrence lease and authorization methods; Product exposes independent context-bound UoWs; Generation exposes `lock_generation()` in its own UoW. The reviewed contracts do not prove these surfaces share one physical transaction or a globally ordered lock sequence.
7. **No production coordinator wiring was found in the bounded runtime scan.** The inspected runtime modules `bot.py`, `commercial.py`, `commercial_storage.py`, `main.py`, and `app/polling.py` contained no references to `ExternalOperationCoordinator` or its caller-owned methods. Direct references were found in the coordinator's own module and its tests. This is a bounded scan, not proof that no indirect or dynamically imported caller exists anywhere in the repository.

## 2. Source evidence and fingerprints

All fingerprints below were read from branch `integration/final-diagnostic-polling-postgres-2026-12-21` at baseline HEAD `fdd3831a2600867fa679db36124d140c79c977f5`.

| File | Blob SHA | Relevant evidence |
|---|---|---|
| `transaction_uow.py` | `2e25c4a1aaa11def71d05e7a495d00e92ca548e1` | Lines 80–100: duplicate payment-lock declarations; lines 165–205: fence protocol; lines 220–295: payment/readiness composition and backend session contract |
| `transaction_manager.py` | `3eac899ac1f0e13f55b5da2c40f6efed86cbd608` | Lines 18–30: payment UoW fields; lines 75–125: session lifecycle and payment composition; lines 127–144: readiness composition |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` | Lines 98–125: `_lock_scope`; lines 180–225: `prepare_in`; lines 235–305: prepare/claim wrappers and `claim_in`; lines 300–405: mark-running/finish seams; lines 405–537: expiry/reconcile seams |
| `external_operation_repository.py` | `867adee80fe546f68f925e91ed4a977c47937eb0` | Lines 153–170: operation UoW declares product-context and payment-scope locks |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | Lines 117–172: independent occurrence claim, authorization, delivery, UNKNOWN, and confirmed-unsent methods |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | Lines 422 onward: context-bound ProductUnitOfWork and separate repository UoW factories |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` | Lines 96–145: GenerationUnitOfWork with explicit `lock_generation()` |
| `tests/test_external_operation_coordinator.py` | `fbc05cb1a34b2a0645575c501f46b1fcbbaef0f2` | Lines 105–115: fake-repository test of `prepare_in` caller-owned behavior; other tests assert domain lock events |
| `tests/test_transaction_uow_contracts.py` | `d74f254eb36638e1c5a0b390f70baa7dc945877e` | Lines 34–48: contract test currently requires `lock_payment_scope` on PaymentExternalOperationCapability |

## 3. Lock acquisition map

### 3.1 Payment

Current path:

1. `DefaultTransactionManager.payment_unit_of_work()` requests one session and builds the exact `PaymentCapabilitySet`.
2. The set contains `authorization_fence`, `payment`, and `external_operations`.
3. Both `PaymentTransactionCapability` and `PaymentExternalOperationCapability` currently expose `lock_payment_scope()`.
4. `ExternalOperationCoordinator._lock_scope()` acquires the payment lock through the operation UoW for PAYMENT operations.

Required direction under O282-02:

- Only `PaymentTransactionCapability` owns/acquires the payment-scope lock.
- The ExternalOperation payment surface receives a caller-owned transaction and must not expose or acquire that lock independently.
- Orchestration acquires the fence first, then the one payment lock, then performs operation persistence in the same transaction.
- Coordinator methods used inside the composition must not reacquire the payment lock.

Current blocker: the present `PaymentExternalOperationCapability` contract and coordinator behavior do not yet implement this ownership boundary.

### 3.2 Authorization fence

The fence protocol states that the caller acquires the fence before any domain lock and uses the same transaction for the expected-version transition. The manager composes the fence only in its payment UoW today.

This establishes a payment composition seam, not a universal fence implementation. There is no reviewed manager-owned reminder or AI UoW proving the same fence row is shared with those workflows.

### 3.3 Product and generation

The operation UoW exposes `lock_product_context(context, allow_closing=...)`. The Generation UoW separately exposes `lock_generation(user_id, generation_id)`. Product UoW is separately context-bound and does not expose an explicit lock method in the reviewed protocol excerpt.

These are distinct protocol-level surfaces. The source contracts do not prove whether a future adapter would map them to the same underlying row lock, nor do they establish their order relative to AuthorizationFence, payment scope, task, quota, or ExternalOperation row locks.

Do not infer that the current order is safe merely because each interface has a lock-like method.

### 3.4 Reminder

ReminderQueueRepository currently exposes its own `claim_occurrence()`, `authorize_delivery()`, `mark_delivered()`, `mark_unknown()`, and `release_confirmed_unsent()` operations. Its `ReminderLease` is a distinct lease model with occurrence identity, lease ID, owner, and expiry.

Under approved O282-04 and O246-02/O246-03, this cannot remain an independent authority for the Telegram provider effect. A future composition must make ExternalOperation's lease/fencing canonical while retaining ReminderOccurrence as schedule identity/revision. The reviewed code does not yet provide that composed UoW.

## 4. ExternalOperationCoordinator call-pattern map

| Method family | Current transaction behavior | Lock behavior | Composition implication |
|---|---|---|---|
| `prepare()` | Opens repository UoW | Calls `prepare_in`, which calls `_lock_scope` | Do not call inside manager UoW |
| `claim()` | Opens repository UoW | `claim_in` calls `_lock_scope` | Use caller-owned seam only after lock ownership is corrected |
| `mark_running()` | Opens repository UoW | `mark_running_in` calls `_lock_scope` | Same |
| `finish()` | Opens repository UoW | `finish_in` calls `_lock_scope` | Same |
| `expire_lease()` | Opens repository UoW | Delegates to `expire_running_in`, which calls `_lock_scope` | Must not nest under manager |
| `reconcile()` | Opens repository UoW | `reconcile_in` calls `_lock_scope` | Must not nest under manager |
| `prepare_in()`, `claim_in()`, `mark_running_in()`, `finish_in()`, `expire_claimed_in()`, `expire_running_in()`, `reconcile_in()` | Caller supplies UoW | Relevant paths still call `_lock_scope` | Transaction ownership can be shared, but lock ownership is not yet compliant |

The `prepare_in` test proves only that the in-memory fake repository's UoW-open counter does not increase when that method is passed an already-open fake UoW. It does not prove that the real backend adapter, the new TransactionManager, or a cross-domain composition works.

## 5. Bounded runtime caller scan

The following current runtime modules were inspected for direct coordinator imports/references and caller-owned method calls:

- `bot.py`
- `commercial.py`
- `commercial_storage.py`
- `main.py`
- `app/polling.py`

No direct references were found in those modules. Direct references were found in:

- `external_operation_coordinator.py` (definitions and its own standalone wrappers);
- `tests/test_external_operation_coordinator.py`;
- `tests/test_external_operation_contract_harness.py`.

This bounded result is consistent with the earlier runtime-to-persistence ownership map: current application paths still use legacy storage. It is not a repository-wide proof of absence and does not rule out indirect construction, plugin wiring, or dynamic imports.

## 6. Required WP01-D contract corrections

Before any implementation packet is drafted, the documentation contract must specify:

1. Remove payment-lock ownership from the ExternalOperation payment capability; retain it only on PaymentTransactionCapability.
2. Separate coordinator state-transition/persistence logic from domain-lock acquisition. Coordinator methods must operate on the caller's already-authorized UoW and must not independently choose or reacquire a domain lock.
3. Keep standalone repository-UoW wrappers only for explicitly standalone workflows that are not nested in a composed transaction; mark them unavailable to composed orchestration.
4. Define exact caller-owned seams for payment, reminder, AI, and any generation/task workflow, including which layer acquires the fence and each domain lock.
5. Define one shared transaction/session identity across every capability participating in a composed operation.
6. Reconcile ReminderOccurrence lease metadata with ExternalOperation's canonical provider-effect lease; no dual independent lease authority.
7. Specify lock ordering per purpose, including fence, generation/product, payment, quota/budget, task/occurrence, and ExternalOperation persistence. If a global order is impossible, document bounded per-purpose orders and prove cross-purpose conflict freedom.
8. Add a runtime wiring inventory and explicit construction sites before claiming the new manager is used by the bot.
9. Preserve the post-commit network boundary and UNKNOWN/no-blind-retry semantics.

## 7. Open proof obligations

The following remain unproven:

- actual SQL/adapter lock behavior and lock order;
- one physical transaction shared by capabilities;
- reminder/AI/payment/product/generation runtime composition;
- Postgres row-lock/CAS behavior and SQLite parity;
- concurrency behavior under two independent sessions;
- whether any indirect or dynamic coordinator caller exists outside the bounded scan;
- global wait-for graph acyclicity.

No source or test change, compile, test execution, database operation, provider call, or production action is authorized by this audit.

## 8. Recommended next step

Complete the WP01-D capability ownership matrix and exact per-purpose lock-order proposal as a documentation-only artifact. Do not edit the Python protocols or coordinator until the owner receives and explicitly approves a separate, narrowly scoped implementation permission packet. G34, O203-06, legal/retention, schema ownership, and provider-semantic gates remain independent prerequisites.
