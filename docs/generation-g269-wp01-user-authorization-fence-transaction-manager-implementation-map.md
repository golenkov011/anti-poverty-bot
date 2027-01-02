# G269 — WP-01 UserAuthorizationFence and TransactionManager Exact Implementation Map

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Reviewed baseline: e09fc18bbd1c938b64771a01d4e394e3ea0645fc
Type: exact source/API/transaction implementation planning; documentation-only; no implementation authorization.

## 1. Objective and hard boundary

WP-01 creates the shared persistence and transaction foundation required by payments, AI, G34 lifecycle, product/task mutations and reminder dispatch. Its purpose is not to introduce one giant transaction or merge domain state machines. It provides:
- one durable per-user authorization serialization point;
- one concrete transaction manager that owns one connection and one commit/rollback;
- narrowly scoped capabilities composed for a specific use case;
- explicit lock ordering and rollback behavior;
- SQLite/PostgreSQL parity.

O246-01..05 are approved architecture decisions. They do not authorize source edits, tests, schema/DDL/migrations, database operations, compile, Actions, provider/Telegram calls, production changes, deployment, merge or PR workflow changes. This document grants no such permission.

## 2. Exact baseline and source fingerprints

Reviewed branch HEAD: e09fc18bbd1c938b64771a01d4e394e3ea0645fc.

| File | Current blob SHA | Current role |
|---|---|---|
| transaction_uow.py | 17bc1a32b33e597d9d50897866a68a82e83bed50 | TransactionPurpose, Payment UoW and read-only readiness Protocols |
| external_operation.py | d7afd92a65e29467398a275a87151cdcceb94f18 | Pure operation identity/status/lease/evidence models |
| external_operation_repository.py | 867adee80fe546f68f925e91ed4a977c47937eb0 | Backend-neutral operation persistence Protocols |
| external_operation_coordinator.py | faa62ff875b5e3e972dd9346408c81e161e06ba3 | Coordinator, caller-owned *_in methods |
| readiness_contracts.py | a52a0c144ca6f36995bcb69e3124796a7786a913 | Read-only readiness DTO/Protocol |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc | G34 lifecycle persistence Protocol |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 | Product/task/plan repository Protocols |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab | Reminder occurrence/lease/receipt/gateway Protocols |
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17 | Current direct SQL storage and independent commits |
| storage.py | c09a051b452123071991cea517d53b124185d91b | get_db() connection context; legacy storage commits |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | Runtime composition and worker startup |

The exact source must be re-fetched before any later edit; these fingerprints are planning anchors, not permission to modify files.

## 3. Current interface gap

### 3.1 transaction_uow.py

Current TransactionPurpose contains PREPARE, CLAIM, FINALIZE, RECONCILE, READINESS. TransactionManager exposes only:
- payment_unit_of_work(purpose=...) returning PaymentComposedUnitOfWork;
- readiness_unit_of_work() returning read-only ReadinessComposedUnitOfWork.

Payment capability currently owns lock_payment_scope(user_id) and the restricted ExternalOperation surface. It deliberately does not include generation/product locking. There is no UserAuthorizationFence capability or generic multi-domain UoW contract.

### 3.2 ExternalOperation contracts

ExternalOperationUnitOfWork can lock product context or payment scope and persist operation/audit/outbox changes. ExternalOperationCoordinator already has prepare_in, claim_in, mark_running_in, finish_in and reconcile_in methods that accept a caller-owned UoW. This is the intended composition seam; it must not be bypassed by opening nested repository UoWs.

However, current coordinator lock behavior is domain-dependent:
- PRODUCT locks a generation context;
- PAYMENT locks payment_user_locks;
- scoped OPERATIONAL currently routes through product-context locking.

A reminder operation must not be made to use scoped OPERATIONAL until a real authorization-fence/occurrence capability and an explicit transaction contract exist. O246-02/03 prohibit a second reminder provider journal and split lease ownership.

### 3.3 Concrete implementation is absent

The reviewed repository interfaces are Protocols. The inspected root runtime still uses legacy storage functions in commercial_storage.py and storage.py, each owning its own connections/commits. No concrete shared TransactionManager/SQLite adapter/PostgreSQL adapter is identified in the runtime composition.

## 4. Target API delta

The following is the proposed minimal API delta; exact Python names are subject to final source-level compatibility review before implementation.

### 4.1 New pure authorization contract

New file candidate: user_authorization_fence.py.

Proposed immutable model:
- UserAuthorizationFenceRecord(user_id, authorization_version, dispatch_blocked, updated_at, reason_code)
- AuthorizationFenceSnapshot(user_id, authorization_version, dispatch_blocked)
- explicit transition command for privacy revoke, AI revoke, account close, and authorized reactivation/consent restoration as legally permitted.

Invariants:
- one row per user;
- version is monotonic and incremented on every fence-relevant state transition;
- dispatch_blocked is explicit, never inferred from missing consent;
- no reset/decrement of version;
- G34 lifecycle state remains separate;
- the fence is the first serialization resource for any action whose authorization can race with revoke/close;
- a fence snapshot is valid only inside the same transaction that checks domain consent/entitlement/task state and writes the provider invocation marker.

Do not store secrets, financial answers or provider payloads in the fence.

### 4.2 Transaction capability delta

Extend transaction_uow.py with narrowly scoped Protocols:
- AuthorizationFenceCapability: lock/read exact user fence; compare expected version; transition version/block state; no general-purpose user-data methods.
- ProductTaskCapability: only task/plan writes required by the approved use case.
- AIAuthorizationAccountingCapability: fence, request reservation/marker/settlement and project-owned budget evidence.
- ReminderOccurrenceCapability: exact occurrence claim/lease/revision CAS, not an independent provider journal.
- LifecycleCapability: only after G34-O1..O5 approval; lock lifecycle record and update exact step/ledger state.
- ExternalOperationCapability: restricted operation methods for the use case.

Introduce a generic ComposedUnitOfWork implementation contract with explicit capability composition. Do not expose a raw connection to handlers. Do not give every use case every capability.

The existing PaymentComposedUnitOfWork remains payment-restricted. It must gain the authorization-fence capability for user-scoped payment flows, but must not gain product-generation locks. Payment serialization remains UserAuthorizationFence → payment_user_locks → payment/intent/subscription/chain rows → ExternalOperation/audit, subject to full proof.

### 4.3 TransactionManager delta

Candidate manager methods:
- user_authorization_unit_of_work(user_id, purpose) for fence-only state changes;
- payment_unit_of_work(user_id, purpose) returning fence + payment + payment ExternalOperation capabilities;
- ai_unit_of_work(user_id, purpose) returning fence + AI accounting + required operation capability;
- product_unit_of_work(user_id, purpose) returning fence + lifecycle only when required + product/task capability;
- reminder_unit_of_work(user_id, purpose) returning fence + reminder occurrence + ExternalOperation capability;
- lifecycle_unit_of_work(user_id, purpose) only after G34 decisions and exact step contract are approved;
- readiness_unit_of_work() remains strictly read-only.

These are candidate interfaces, not an approved proliferation of independent managers. Prefer one unit_of_work(purpose, scope) factory returning a typed capability set if that is safer and clearer. Final API must prevent capability escalation and must be statically inspectable.

Every UoW:
1. validates purpose/scope/capability before opening or using a connection;
2. opens exactly one connection;
3. begins one explicit transaction;
4. exposes only authorized capabilities;
5. commits exactly once on clean exit;
6. rolls back on any exception or cancellation;
7. closes connection in all cases;
8. never performs network I/O;
9. never runs DDL or implicit migrations;
10. never calls a legacy helper that opens another connection or commits independently.

## 5. Proposed persistent schema boundary

Candidate schema objects, subject to separate schema approval:
- user_authorization_fences: one durable row per user, monotonic version, explicit dispatch block, timestamps and bounded reason code.
- external_operations: generic operation identity, domain, operation type, status, immutable fingerprint, workflow correlation, lease/fencing, invocation marker and terminal evidence references.
- external_operation_identity_aliases: versioned HMAC aliases with unique ownership.
- external_operation_audit_events: bounded append-only audit events within approved retention.
- external_operation_notifications: optional outbox only if a concrete notification consumer is approved.
- G34 lifecycle tables: separate, only after G34-O1..O5 and D/O-113 retention decisions.

Do not create a reminder-specific provider operation table. Reminder occurrence identity/revision/next schedule belongs to reminder-domain state; the generic ExternalOperation owns the Telegram provider effect. A reminder occurrence references the one canonical operation.

Do not choose retention duration, HMAC key storage or backup location in this document. D-01/D-02/D-09 and O-113 decisions remain blockers.

## 6. Proposed transaction and lock contracts

The candidate global order is not yet proven. The minimum target direction consistent with O246 is:
1. UserAuthorizationFence row (first).
2. G34 lifecycle row only when participating in close/revoke.
3. Exactly one domain serialization resource for the operation.
4. Domain rows in their proven local order.
5. ExternalOperation state/audit/outbox in the same transaction as the authorization/provider marker.
6. Commit.
7. Telegram/provider network call outside the transaction.
8. Persist provider outcome/reconciliation in a new transaction, rechecking exact lease/fence and relevant authorization state.

Specific constraints:
- Payment: fence → payment_user_locks → payment/intent/subscription/chain rows → ExternalOperation/audit.
- AI: fence → period/request serialization → ai_requests → confirmations when applicable → ai_usage/project budget rows. This must be reconciled with deletion/close before approval.
- Reminder: fence → one canonical occurrence lease/operation claim → task/reminder rows and schedule revision. No separate reminder lease authority if ExternalOperation owns the provider effect.
- G34 close: fence first, lifecycle step second; external provider operation handoff uses the same generic ExternalOperation. Exact lifecycle/domain lock composition remains blocked on G34 decisions.
- Product/task: fence → active lifecycle check if relevant → task/plan rows → reminder occurrence revision.

No handler may acquire a domain lock and then attempt to acquire the user fence. No nested UoW. No transaction may span Telegram/provider network I/O.

## 7. Exact implementation files and work packages

| Package | Files | Scope | Prerequisite |
|---|---|---|---|
| WP01-A pure contract | new user_authorization_fence.py; transaction_uow.py | DTOs, transitions, capability Protocols, purpose matrix | Separate source approval |
| WP01-B generic transaction backend | new transaction_manager.py; new backend-specific adapter module(s) | connection lifecycle, explicit begin/commit/rollback, capability factory | WP01-A; source approval |
| WP01-C SQLite adapters | new sqlite_transaction_adapter.py and repository adapters or one bounded module | SQLite locking/transactions, FK enablement, SQL parity | WP01-B; schema approval |
| WP01-D PostgreSQL adapters | new postgres_transaction_adapter.py and repository adapters or one bounded module | row locks/CAS/advisory locks, connection ownership | WP01-B; schema approval; isolated DB approval for verification |
| WP01-E authorization persistence | user_authorization_fence.py plus adapter module(s) | atomic create/read/lock/CAS/version increment | WP01-A/B; D-01/D-02 decisions |
| WP01-F ExternalOperation persistence | new external_operation_sqlite_repository.py, external_operation_postgres_repository.py or a single dialect-safe adapter | operations, aliases, audit, CAS, lease/fencing, readiness | O150 decisions; schema/retention approval |
| WP01-G runtime composition | main.py, commercial_storage.py, storage.py only where explicit use-case adapters are introduced | dependency wiring; no wholesale legacy rewrite | WP01-B..F; caller-specific approvals |
| WP01-H migration/readiness | new versioned migration(s), readiness checks in readiness_contracts.py | explicit schema version, preflight, non-destructive upgrade/rollback plan | D-01/D-02/D-08/D-09/O-113 and separate migration permission |

File names above are candidates, not existing files. Do not create them until exact source scopes and schema are approved.

## 8. Required acceptance matrix

### Pure contract
- Fence version strictly increases; no reset/decrement.
- Concurrent expected-version transitions: exactly one succeeds.
- Blocked fence rejects dispatch authorization.
- Missing fence row fails closed; it is not silently treated as unblocked.
- Consent/entitlement remains separate from dispatch-block state.

### Transaction manager
- One connection per UoW; no hidden second connection.
- Exactly one commit on success; rollback on exception/cancellation.
- Connection closes on every path.
- Capability unavailable outside its purpose.
- READINESS cannot mutate; no DDL from UoW.
- Nested UoW and legacy auto-commit helper calls are rejected/detected.

### SQLite
- BEGIN IMMEDIATE or equivalent chosen consistently for write UoWs.
- FK enforcement is explicitly enabled and verified per connection.
- rollback/failure injection leaves no partial fence/operation/audit state.
- concurrent writer behavior and busy timeout are deterministic and bounded.

### PostgreSQL
- fence row creation/lock/CAS works with two concurrent sessions;
- stale version update rowcount is zero and transaction fails closed;
- payment mutex and AI advisory/row lock order has no cycle;
- unique alias/operation insert races resolve to one logical operation;
- deadlock timeout and rollback behavior are tested with deterministic barriers.

### Cross-context
- revoke/close wins before marker → no provider call;
- marker wins first → operation evidence survives and is reconciled, later occurrences blocked;
- ExternalOperation RUNNING marker and fence snapshot commit atomically;
- Telegram/provider is never called while transaction is open;
- post-provider finalization checks exact lease/fence and does not overwrite newer state.

## 9. Blockers and sequencing constraints

1. G34-O1..O5 remain unapproved. Do not implement lifecycle schema/adapter or lifecycle lock composition as final.
2. D-01/D-02/D-08/D-09 and O-113 retention/legal decisions constrain region, key management, schema and recovery.
3. Detailed O203-06 quota semantics remain unresolved; do not silently change AI quota period/counting.
4. O246 approves one canonical lease/fencing authority and atomic marker boundary, but exact global lock order still requires G266 proof obligations and two-session tests.
5. Current GitHub Actions quota restrictions remain as previously recorded; do not invoke Actions without separate authorization.
6. No compile or tests without their separate permission, even if source permission is later granted.

## 10. Separate permission packet required before implementation

Before WP-01 source work, request distinct, exact approvals for:
- pure Python contract source edits (new fence model and transaction capability Protocols);
- concrete transaction-manager and adapter source edits;
- ExternalOperation persistence adapter source edits;
- test authoring for pure/SQLite/PostgreSQL contracts;
- local compile;
- local isolated SQLite test execution;
- isolated Neon test-branch schema/migration and PostgreSQL test execution;
- GitHub Actions execution after quota reset;
- runtime composition and any production-facing caller changes.

No single broad “continue” is to be interpreted as approval for all these categories.

## 11. Non-actions

G269 is documentation-only:
- no source or test files changed or authored;
- no compile or tests executed;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API calls;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

G269 creates no new implementation permission. All existing approvals remain limited to their exact recorded scope.
