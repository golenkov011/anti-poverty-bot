# G245 — Reminder Contract to ExternalOperation Conformance Gap

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only static contract conformance review.

## 1. Purpose and conclusion

G245 compares the already existing pure reminder queue contract with G240's unified delivery acceptance contract and the approved generic ExternalOperation architecture.

**Conclusion:** the repository already contains useful pure reminder types and Protocols in reminder_repository.py. They are not wired into the live reminder worker, and no concrete reminder queue adapter, generic ExternalOperation adapter for reminder sends, or shared authorization-fence transaction is present in the reviewed runtime.

The existing contract is a partial foundation, not a completed delivery implementation. It must be reconciled with G240 before any adapter or schema work. This document does not authorize changes.

## 2. Exact source baseline

| File | Blob SHA |
|---|---|
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab |
| external_operation.py | d7afd92a65e29467398a275a87151cdcceb94f18 |
| external_operation_repository.py | 867adee80fe546f68f925e91ed4a977c47937eb0 |
| external_operation_coordinator.py | faa62ff875b5e3e972dd9346408c81e161e06ba3 |
| transaction_uow.py | 17bc1a32b33e597d9d50897866a68a82e83bed50 |
| generation_models.py | d81ae490e2e7f8b9386bd45042cf7b33520f96e4 |
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 |
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17 |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |

## 3. Existing reminder contract — confirmed source facts

reminder_repository.py defines:
- ReminderDeliveryState: CLAIMED, DELIVERED, UNKNOWN, NEEDS_REVIEW, CANCELLED;
- ReminderOccurrence: occurrence_id, UserDataContext, kind (user/task), due_at, optional task_id;
- ReminderLease: occurrence_id, lease_id, lease_owner, lease_expires_at, fence_version;
- ReminderDeliveryReceipt: occurrence_id, telegram_message_id, delivered_at;
- ReminderDeliveryAuthorization: occurrence_id, lease_id, UserDataContext, authorized_at, authorization_expires_at, fence_version;
- ReminderQueueRepository Protocol:
  - list_due_occurrences;
  - claim_occurrence;
  - authorize_delivery;
  - mark_delivered;
  - mark_unknown;
  - release_confirmed_unsent;
- ReminderDeliveryGateway Protocol with async send outside the database transaction.

The module's own docstring explicitly says it contains pure interfaces only: no Telegram client, DB adapter, scheduler loop, SQL, environment access or live delivery behavior.

## 4. Conformance against G240

| G240 requirement | Existing contract | Assessment |
|---|---|---|
| Stable occurrence identity | UUID occurrence_id | Partial: no immutable schedule_revision or canonical schedule fingerprint in ReminderOccurrence |
| User/task distinction | kind=user/task and task_id validation | Present |
| Generation context | UserDataContext required | Present in DTO, but legacy live worker does not capture/pass this context |
| Durable lease | lease_id, owner, expiry, fence_version | Protocol-level only; no concrete persistence/atomic claim |
| Authorization linearization | authorize_delivery bound to lease and UserDataContext | Partial: no explicit authorization-generation field beyond context/fence_version; no wired UserAuthorizationFence transaction |
| Invocation marker | authorize_delivery doc says send immediately; G240 requires durable RUNNING before provider call | Not explicit in reminder DTO/state; must be bound to generic ExternalOperation RUNNING transition in one transaction |
| Confirmed success | DELIVERED and receipt | Partial: no schedule revision CAS contract or operation audit correlation in receipt |
| Ambiguous outcome | UNKNOWN, NEEDS_REVIEW | Present at high level; no recovery/reconciliation API in ReminderQueueRepository |
| Definitive rejection | release_confirmed_unsent(retry_at, reason_code) | Partial: no explicit provider rejection evidence type or terminal/retryable policy |
| Cancel before invocation | CANCELLED | Present as enum, but no repository method to cancel/supersede occurrence |
| Superseded schedule | none | Missing; G240 requires explicit superseded occurrence and stale revision rejection |
| Schedule advancement | mark_delivered(next_due_at) | Partial: no expected schedule_revision argument or explicit compare-and-set contract |
| Restart recovery | none | Missing expired CLAIMED/RUNNING recovery methods |
| Cross-process safety | claim_occurrence described atomic | Protocol claim only; no adapter or two-session evidence |
| SQLite/PostgreSQL parity | backend-neutral Protocol | No concrete backend or parity proof |

## 5. ExternalOperation compatibility and unresolved integration

### 5.1 Existing generic domain/status model

external_operation.py currently defines:
- domains PRODUCT, PAYMENT, OPERATIONAL;
- statuses PREPARED, CLAIMED, RUNNING, SUCCEEDED, RETRYABLE_FAILURE, UNKNOWN, NEEDS_REVIEW, CANCELLED.

This generic status vocabulary can represent the major external-effect lifecycle states, but reminder schedule semantics (READY/SUPERSEDED and schedule revision) remain reminder-owned domain data. Do not duplicate the whole external-operation state machine in a separate reminder journal.

### 5.2 Scoped OPERATIONAL lock behavior

ExternalOperationEnvelope allows a scoped OPERATIONAL operation with user_id and generation_id supplied together. ExternalOperationCoordinator._lock_scope requires an ExternalOperationUnitOfWork and UserDataContext for such an operation, validates the user/generation match, then calls lock_product_context(context).

This is a material integration question:
- reminder sends are user-scoped external effects;
- ReminderOccurrence already requires UserDataContext;
- the current legacy reminder worker has no generation-context capture;
- G240/O203-04 requires UserAuthorizationFence to be the send authorization linearization point;
- the current scoped OPERATIONAL coordinator locks product context, but the reviewed TransactionManager/ExternalOperation UoW contracts do not establish that the per-user authorization fence is acquired first.

Therefore it is not safe to wire reminder sends into scoped OPERATIONAL merely by constructing an envelope. The eventual adapter must prove the order UserAuthorizationFence → applicable lifecycle/generation close context → one external-operation/occurrence lease → local reminder/task rows → audit/outbox, or use explicit short transactions and durable handoffs where a common UoW cannot be proven.

### 5.3 TransactionManager gap

The reviewed TransactionManager Protocol exposes payment_unit_of_work and readiness_unit_of_work. The generic ExternalOperationUnitOfWork Protocol describes generation-context and payment-scope locks, but no concrete shared SQLite/PostgreSQL transaction manager or reminder-capable authorization-fence UoW is wired into main.py/commercial.py.

Payment UoW must remain payment-scoped and must not silently acquire product-generation or reminder locks. Reminder support requires an explicitly designed purpose/capability boundary, not reuse of PaymentComposedUnitOfWork.

## 6. Exact contract delta required before implementation

The following delta is recommended for a future owner-reviewed contract update. No source changes are made here.

### D-245-A — Occurrence identity and revision

Extend the reminder occurrence contract to carry:
- immutable schedule_revision (positive monotonic version);
- exact scheduled_at UTC instant;
- stable resource identity (user reminder or task reminder);
- optional immutable task display snapshot/version, only if approved by retention policy.

All completion methods must accept the expected occurrence ID and schedule revision. Timestamp-only matching is insufficient.

### D-245-B — Explicit transition semantics

Keep generic ExternalOperation as the external-effect journal. Reminder domain projection should explicitly model:
- due/ready occurrence;
- claimed lease;
- invocation marker linked to ExternalOperation RUNNING;
- delivered receipt linked to ExternalOperation SUCCEEDED;
- UNKNOWN/NEEDS_REVIEW;
- cancelled before invocation;
- superseded before invocation.

Do not create a second durable provider-attempt ledger. A reminder-specific schedule projection may be separate from ExternalOperation, but must reference the one canonical operation identity.

### D-245-C — Recovery and reconciliation

Add explicit contract operations for:
- release expired CLAIMED only with ClaimNotStartedProof;
- expire RUNNING to UNKNOWN;
- reconcile UNKNOWN only with VerifiedExternalOperationEvidence or explicit review resolution;
- cancel/supersede only before invocation marker;
- retry only after evidence proves provider rejection/non-acceptance and policy permits a new attempt.

No UNKNOWN operation may be auto-claimed for Telegram resend.

### D-245-D — Authorization and transaction composition

The authorization operation must:
- acquire UserAuthorizationFence first;
- verify current consent, entitlement, opt-in and (for task reminder) task state/revision;
- verify exact lease/fencing token;
- commit durable ExternalOperation RUNNING/invocation marker and reminder authorization evidence;
- release all DB locks before Telegram I/O.

G34 close integration and global lock order remain prerequisites. No nested legacy get_db() helper may be called inside a composed transaction.

### D-245-E — Receipt and schedule CAS

A successful Telegram receipt must include the exact occurrence identity and provider message ID. Finalization must atomically:
- mark the generic ExternalOperation SUCCEEDED;
- persist the minimal receipt;
- advance the reminder schedule only when expected schedule_revision still matches;
- write the audit event.

If the schedule was superseded while the provider call was in flight, retain the receipt for the old occurrence but do not mutate the new schedule.

## 7. Existing test and runtime evidence

No concrete implementation is established by the Protocol definitions alone. The following evidence remains absent from the reviewed scope:
- concrete SQLite reminder queue repository;
- concrete PostgreSQL reminder queue repository;
- transaction manager that composes UserAuthorizationFence, G34 context, ExternalOperation and reminder schedule;
- runtime dispatcher replacing legacy read-check-send-advance flow;
- two-worker claim tests;
- crash recovery after RUNNING marker;
- Telegram success followed by local commit failure;
- UNKNOWN reconciliation and no-resend proof;
- task reschedule/completion versus send authorization concurrency;
- SQLite/PostgreSQL parity and rollback tests.

The legacy reminder worker in commercial.py remains the active runtime path described by G233/G238.

## 8. Implementation dependency order

1. Owner closes R241-D01..D07 or explicitly defers each with an accepted behavior.
2. Close D-06 and applicable O-113 decisions for reminder delivery evidence/retention.
3. Close G34-O1..O5 and establish how reminder send is blocked by close/revoke.
4. Complete G215/G242 lock-order and writer proof.
5. Freeze reminder occurrence/revision DTO delta and generic ExternalOperation mapping.
6. Approve exact source-file scope for pure contract changes.
7. Separately approve persistence schema/migration and isolated SQLite/PostgreSQL adapters.
8. Separately approve test authoring and test execution.
9. Only after acceptance evidence, approve runtime worker replacement and production cutover.

## 9. Non-actions

G245 is documentation-only:
- no source or test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.

## 10. Next safe step

G246 should be a narrow owner/implementation packet that resolves the exact seam between scoped OPERATIONAL ExternalOperation and UserAuthorizationFence for reminders, without changing code. It must explicitly decide whether the operation uses the current generation-scoped lock context, a new authorization-fence capability in the generic UoW, or a staged durable handoff. No new domain enum, UoW or schema change should be made until that seam is approved.
