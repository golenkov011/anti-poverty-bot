# G101 — existing Protocol review against G100 pure-interface delta

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC SOURCE REVIEW / NO IMPLEMENTATION  
**Основа:** G100 pure interface delta; current source files fetched from the integration branch.

## 1. Scope and evidence

Reviewed exact current branch files:

| File | Blob SHA | Review |
|---|---|---|
| generation_models.py | d81ae490e2e7f8b9386bd45042cf7b33520f96e4 | declarations, DTOs and Protocol methods |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc | declarations, DTOs and Protocol methods |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 | declarations, DTOs and Protocol methods |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab | declarations, DTOs and Protocol methods |
| external_operation.py | 18ab2b92b7b81efc3832c8810d95fb812cead97a | declarations, DTOs and Protocol methods |
| external_operation_repository.py | 8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0 | declarations, DTOs and Protocol methods |
| external_operation_coordinator.py | 6cfc0eb0027c28ee43996a2698cce61a9c0679f0 | declarations, DTOs and Protocol methods |

This is a bounded review of the seven listed files. It does not claim that no similar declaration exists elsewhere in the repository unless explicitly confirmed by a repository-wide search. No code was changed, no module imported or executed, and no tests/compile/Actions/DB/runtime work was performed.

## 2. Existing pure contracts confirmed

### 2.1 Generation foundation

- generation_models.py defines GenerationState, GenerationCloseReason, GenerationOperationStatus, typed generation errors, immutable UserDataContext and fingerprint helpers.
- UserDataContext fields include user_id, generation_id, generation_no, consent_version, captured_at and context_fingerprint.
- generation_repository.py defines GenerationUnitOfWork with generation lock/read/open/CAS and lifecycle operation read/write/scan methods.
- GenerationRepository exposes unit_of_work() and schema_ready() -> bool.

**Gap against G100/G93:** no structured ReadinessReport in this Protocol; no composed UoW that provides generation + consent + product + lifecycle journal + deletion ledger capabilities on one connection; no consent evidence repository in the reviewed set.

### 2.2 Product contracts

product_repository.py already defines:
- core ProductUnitOfWork and ProductRepository;
- ProductPlanUnitOfWork / ProductPlanRepository;
- ExpenseBreakdownUnitOfWork / ExpenseBreakdownRepository;
- ReminderSettingsUnitOfWork / ReminderSettingsRepository;
- immutable DTOs for product owner, diagnostic progress, snapshots, plans, tasks, schedule events, expenses, reminder settings and diagnostic finalization receipt/result.

**Gap against G100/G93:** these are pure contracts only. No concrete SQLite/PostgreSQL adapters or caller propagation proof. ProductOwnerKey is generation scoped, but shared OPS1-F lifecycle lock is not provided by ProductRepository itself.

### 2.3 Reminder contracts

reminder_repository.py defines:
- ReminderOccurrence;
- ReminderLease;
- ReminderDeliveryReceipt;
- ReminderDeliveryAuthorization;
- ReminderQueueRepository methods for due listing, claim, authorization, delivered/unknown/release;
- ReminderDeliveryGateway Protocol.

**Gap:** no durable queue adapter, delivery worker integration or Telegram delivery reconciliation proof. D-06 remains open.

### 2.4 External operation contracts

external_operation.py defines operation domains/statuses, immutable envelope/record, lease/fencing transition helpers and validation functions.

external_operation_repository.py defines:
- ExternalOperationUnitOfWork;
- product-context lock and separate payment-scope lock;
- operation insert/get/claim/transition/lease expiry/UNKNOWN reconciliation;
- audit and notification enqueue;
- bounded due/unresolved scans;
- ExternalOperationRepository.unit_of_work() and schema_ready() -> bool.

external_operation_coordinator.py defines an orchestration class with prepare/claim/mark_running/finish/expire/reconcile operations.

**Gap:** this is not a PaymentRepository, AIAccountingRepository, ConsentEvidenceRepository or full LifecycleCloseCoordinator. A payment-scope lock method alone does not provide payment ledger/entitlement/refund/chain operations. An external operation journal is not a global provider accounting ledger.

## 3. Exact interface delta register

| Area | Existing state in reviewed files | Required additive contract | Current gap |
|---|---|---|---|
| C1 consent evidence | no ConsentEvidenceRepository/ConsentEvidenceContext declaration in reviewed set | append immutable purpose/policy evidence; read projections; explicit grant/revoke | MISSING |
| OPS1-F lifecycle | GenerationRepository and ExternalOperationRepository primitives exist | shared lifecycle mutex composition, immutable context capture/fence, deletion ledger port | PARTIAL |
| PAY1 payments | payment-scope lock only in ExternalOperationUnitOfWork | PaymentRepository/PaymentUnitOfWork, payment inbox, intent, charge/chain, refund, recovery, entitlement | MISSING |
| AI1 accounting | external operation primitives only | AIAccountingRepository, global budget/accounting events, quota ledger separation | MISSING |
| AI request | no canonical AIRequestCoordinator declaration in reviewed set | G44 coordinator ports and request state transitions | MISSING |
| P1/P2 product | product/reminder Protocols exist | concrete adapters, composed transaction ownership, caller migration | CONTRACT ONLY |
| S0 readiness | schema_ready() -> bool on two repository Protocols | structured SchemaReadinessReport, registry receipt validation, startup token | INCOMPLETE |
| Operational | no Clock/OperationalReadModel Protocol in reviewed set | Clock.now and bounded read model port | MISSING |
| OPS1-C | operation coordinator exists for external operations | lifecycle close saga, allowlisted versioned procedures, deletion ledger/recovery | MISSING |

## 4. Important non-equivalences

The following must not be conflated:

1. GenerationRepository is not ConsentRepository. Generation state does not establish historical consent evidence.
2. ProductRepository is not a lifecycle coordinator. A ProductOwnerKey does not serialize product writes against revoke/delete.
3. ExternalOperationRepository is not PaymentRepository. Payment scope locking does not implement charge, entitlement, refund or subscription-chain integrity.
4. ExternalOperationRepository is not AIAccountingRepository. Operation state does not establish provider spend, reservations, credits or global budget.
5. ReminderQueueRepository is not a Telegram delivery adapter. It defines ports and authorization DTOs, not actual external delivery semantics.
6. schema_ready() -> bool is not the G93 structured readiness report and cannot prove per-context migration receipts or restore replay.
7. ExternalOperationCoordinator is not OPS1-C lifecycle close orchestration.

## 5. Safe additive work versus owner-gated work

### Pure contract additions that can be drafted without encoding policy

- typed SchemaReadinessReport and readiness status DTO;
- Clock Protocol and narrow OperationalReadModel Protocol;
- DTO field inventory for PaymentContext without generation_id;
- DTO field inventory for ConsentEvidenceContext while leaving D-03 generation binding undecided;
- AI accounting event DTO names/types aligned to G42, without provider pricing policy;
- composed UoW capability interfaces with explicit purpose enum and transaction-bound adapter ownership.

These remain design candidates until a separately approved implementation slice is agreed.

### Must remain blocked by owner decisions

- consent grant/revoke/generation binding and legacy re-consent (D-03);
- key custody/fingerprint policy (D-02);
- payment entitlement/refund/retention/recovery (D-01/D-04/D-09/D-10);
- AI provider/data/budget policy (D-05 plus D-02/D-08/D-09/D-10);
- reminder timeout/duplicate-send policy (D-06);
- product ownership/key mapping (D-07/D-08);
- lifecycle state machine and close procedures (G34).

## 6. Implementation order

1. Obtain explicit G34 and applicable D decisions.
2. Add policy-neutral pure DTOs/Protocols for readiness, consent evidence, payment, AI accounting, Clock and OperationalReadModel.
3. Define composed transaction manager/UoW purpose capabilities over the same connection.
4. Implement isolated SQLite/PostgreSQL adapters only after exact target and test permissions.
5. Integrate domain coordinators and migrate callers in G96 order.
6. Run authorized contract, parity, concurrency, crash/restore and regression tests.
7. Close caller rows only with exact source and runtime evidence.

## 7. Result

The reviewed repository already contains meaningful pure foundations for generation, product, reminder and external operations. The major missing contracts remain C1 consent evidence, PAY1 payment repository, AI1 provider accounting/request coordination, structured S0 readiness, and OPS1-C lifecycle close saga.

**No runtime implementation was added by G101.**  
**Caller closure: 0 proven.**  
**Owner decisions: OPEN.**  
**Tests/DB/Actions: NOT RUN.**  
**Release: NO-GO.**

## 8. Next safe package

G102 may draft the policy-neutral DTO inventory and composed UoW capability map identified in section 5, still as documentation only. Any source-code implementation, schema work or restricted verification will be paused for explicit permission.
