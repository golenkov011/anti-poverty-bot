# G149 — ExternalOperation Option A: Exact Implementation Plan and Approval Boundaries

**Date:** 2026-12-23  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** architecture direction A approved by owner; detailed implementation and schema decisions remain pending  
**Type:** documentation-only implementation plan; no source or database authorization

## 1. Owner decision recorded

The owner approved **G148 Option A**: implement the existing generic ExternalOperation persistence contract rather than create a separate payment-only journal.

This approval selects the architecture direction only. It does not approve:
- edits or creation of source files;
- DDL, schema, migration, backup, database inspection or writes;
- test authoring, compilation or test execution;
- GitHub Actions before 2027-01-01;
- Telegram API calls, non-production provider integration or live payments;
- changes to production, `main`, Infrlo, Neon production branch, services or environment;
- deployment, restart, merge or PR workflow changes.

All previously established project permissions and timing gates remain in force. The G143 isolated SQLite test approval is limited to G143; it does not authorize G145 or G149 tests.

## 2. Current source evidence and architectural consequence

The exact branch was re-read before preparing this plan.

| File | Current blob SHA | Current role / gap |
|---|---|---|
| `external_operation.py` | `18ab2b92b7b81efc3832c8810d95fb812cead97a` | Pure envelope/state machine; has PAYMENT domain, owner, operation type, provider, fingerprint, external-reference hash, lease/fence states. |
| `external_operation_repository.py` | `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0` | Protocol only; no concrete persistence adapter. |
| `external_operation_coordinator.py` | `6cfc0eb0027c28ee43996a2698cce61a9c0679f0` | Coordinator opens its own repository UoW; no composed-UoW injection. |
| `generation_models.py` | `d81ae490e2e7f8b9386bd45042cf7b33520f96e4` | Fingerprint value type exists; current builder requires generation_id and is unsuitable for PAYMENT identity as-is. |
| `readiness_contracts.py` | `bd89c4912c9fbad657c28d7c75c32f3a10ee1b5d` | Readiness DTO/Protocol only; no concrete readiness adapter. |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | Existing backend selector and connection helpers; current DB context ownership must be reconciled with G106 before reuse. |
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | Existing payment SQL and refund state; no generic operation journal integration. |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | Telegram refund/cancellation handlers and network boundaries. |

G106 separately specifies a composition-level TransactionManager and purpose-bound ComposedUnitOfWork. G105 found no proven shared physical transaction across the existing domain repositories. Therefore, a standalone ExternalOperation adapter alone is insufficient: refund operation outcome and payment/refund local finalization must be made atomic through a shared transaction scope. The implementation must not nest the current coordinator's own UoW inside a payment transaction.

## 3. Target architecture

Use one generic operation model and one persistent journal for all domains. For this payment slice:

- domain: `PAYMENT`;
- provider: `telegram`;
- operation types:
  - `telegram_stars_cancel_auto_renew`;
  - `telegram_stars_refund_payment`;
- one operation record per canonical external effect;
- a stable non-secret identity hash for deduplication;
- separate lease owner, lease token, expiry and fencing version;
- append-only transition audit in the same DB transaction as every operation mutation;
- a workflow correlation identity linking cancellation and refund as stages of one recoverable saga;
- exact Payment UoW and ExternalOperation UoW views backed by the same physical connection/transaction for payment finalization;
- Telegram network calls only after the transaction scope exits;
- UNKNOWN outcomes reconciled from exact provider evidence; never blindly retried.

No second payment-specific operation table/journal is to be created.

## 4. File-by-file work plan

The paths below are the proposed implementation boundary. They are not yet authorized for modification. Before any source approval, fetch each exact current file and re-confirm its SHA.

### Phase P0 — close design contracts before coding

| File / artifact | Planned work | Required result |
|---|---|---|
| `external_operation.py` | Review whether the existing envelope fields can express PAYMENT identity and saga correlation without weakening PRODUCT validation. Add only a minimal PAYMENT-safe fingerprint/identity helper or optional correlation field if proven necessary. | PAYMENT identity does not require or fabricate generation_id; PRODUCT remains generation-bound. |
| `external_operation_repository.py` | Specify lookup by canonical identity and deterministic duplicate-prepare behavior. Preserve one-UoW atomic operation+audit semantics. | Concurrent duplicate prepare cannot create two executable operations. |
| `external_operation_coordinator.py` | Define a transaction-bound coordinator entry point that accepts an already-open ExternalOperationUnitOfWork, while preserving a safe standalone purpose for simple operations. | No nested UoW; prepare/claim/transition can be composed by an outer use case. |
| `transaction_uow.py` (new candidate) | Define G106 application contracts: TransactionPurpose, TransactionManager, purpose-bound ComposedUnitOfWork and Payment/ExternalOperation capability access. | One transaction manager owns one connection and one commit/rollback. |
| G149/G148 decision register | Freeze canonical identity, saga correlation, lease and recovery policy, audit fields and retention dependency. | No ambiguous schema or caller contract is handed to implementation. |

**Critical identity note:** the current `GenerationOperationFingerprint` is a SHA-256 value type, but the existing generation fingerprint builder requires a generation UUID. PAYMENT operations must not invent a generation. The implementation must define a PAYMENT-specific deterministic fingerprint from non-secret fields and an exact charge/chain reference hash. Candidate uniqueness is `(domain, user_id, provider, operation_type, external_reference_hash)`; this must be validated against duplicate and cross-user cases before DDL approval.

### Phase P1 — generic persistent ExternalOperation foundation

| File / artifact | Planned work | Required result |
|---|---|---|
| `external_operation_sqlite.py` (new candidate) | SQLite implementation of operation repository/UoW using a caller-owned connection. | Correct BEGIN/commit/rollback, exact CAS/rowcount, lock semantics, uniqueness and audit atomicity. |
| `external_operation_postgres.py` (new candidate) | PostgreSQL implementation of the same contracts using a caller-owned connection. | Same observable contract and concurrency semantics as SQLite. |
| `transaction_uow.py` | Finalize application-level transaction/capability interfaces after P0. | No raw connection exposed to handlers; no nested UoW. |
| `transaction_sqlite.py` (new candidate) | SQLite TransactionManager and transaction-bound capability composition. | Exactly one connection/transaction per composed UoW. |
| `transaction_postgres.py` (new candidate) | PostgreSQL TransactionManager and transaction-bound capability composition. | Same commit/rollback, lock order and capability restrictions. |
| `readiness_contracts.py` and a new concrete readiness adapter (name to be frozen at P0) | Read-only check of required operation schema version, tables, indexes/constraints and migration receipt. | Missing/incompatible schema returns NOT_READY; readiness performs no DDL/DML. |

Adapter modules must not open a second connection behind a supplied UoW. They must not call Telegram, log secrets, or run migrations on import/startup.

### Phase P2 — PAYMENT capability and atomic local finalization

| File / artifact | Planned work | Required result |
|---|---|---|
| `payment_repository.py` (new candidate) | Define PaymentOwnerKey/PaymentUnitOfWork contract only if no existing exact reusable contract exists after a final collision review. | Exact charge, intent, event, chain, subscription and refund-review operations; no generation_id. |
| `payment_sqlite.py` (new candidate) | SQLite transaction-bound Payment adapter. | Payment writes use the same connection as ExternalOperation within composed UoW. |
| `payment_postgres.py` (new candidate) | PostgreSQL transaction-bound Payment adapter. | Equivalent SQL semantics, rowcount and locking. |
| `commercial_storage.py` | Keep current public APIs temporarily; route only the specifically approved refund/cancellation operations through the new application service after compatibility review. Remove duplicate SQL ownership only after all mapped callers are migrated. | No unrelated commercial feature regression; legacy payment paths remain explicit until cutover approval. |

No changes to other commercial features, tariff logic, account deletion, AI, reminders or product flows are included in this payment slice.

### Phase P3 — application orchestration and Telegram boundary

| File / artifact | Planned work | Required result |
|---|---|---|
| `external_operation_coordinator.py` | Use the generic journal for prepare/claim/running/finish/expire/reconcile; all writes audited atomically. | Lease/fence behavior is provider-independent. |
| New payment refund application coordinator (candidate: `payment_refund_coordinator.py`) | Orchestrate operation state, Payment UoW and saga stages. | One refund operation per exact charge; local finalization idempotent; no Telegram call in DB transaction. |
| `commercial.py` | Replace only the refund and auto-renew cancellation handler path after exact approval. Network calls remain outside UoW. | Two simultaneous handlers cannot both own the same live refund operation. |
| New provider adapter (candidate: `telegram_stars_refund_gateway.py`) | Isolate Telegram cancellation/refund/history calls behind a narrow gateway and typed outcomes. | Definitive rejection vs UNKNOWN is explicit; no blind retry on timeout/disconnect. |

The provider gateway must not be added to the transaction manager or repository layer.

### Phase P4 — controlled integration and release evidence

| Artifact | Planned work | Required result |
|---|---|---|
| `tests/test_external_operation_repository.py` (new candidate) | Contract tests for both backends. | Unique identity, transactional audit, CAS, lease, fencing, UNKNOWN and rollback. |
| `tests/test_payment_refund_operations.py` (new candidate) | Refund/saga tests with fake provider only. | Concurrent handlers, crash points, idempotent finalization, no duplicate provider call. |
| `tests/test_payment_refund_postgres.py` (new candidate) | Isolated Neon test-branch integration tests only after explicit approval. | PostgreSQL lock/transaction parity. |
| Migration artifact(s), exact paths assigned only after schema review | Additive schema and versioned receipt, never startup DDL. | Preflight, checksum, recovery and readiness proof. |
| G150+ evidence record | Static review and then separately authorized runtime evidence. | Clear implemented / unverified / verified status per acceptance gate. |

Test authoring and test execution are separate approvals. No Actions are to be run before 2027-01-01 absent separate explicit permission.

## 5. Proposed logical schema — not approved DDL

The physical schema must be designed only after the owner decisions below and the existing G34/schema gates.

### 5.1 Operation record

Required logical fields:
- `operation_id` UUID primary key;
- `domain`, `user_id`, `operation_type`, `provider`;
- `fingerprint` SHA-256;
- `external_reference_hash` SHA-256, non-null for these PAYMENT operations;
- optional `workflow_id` UUID for cancellation/refund saga correlation;
- `status`, `attempt_count`, `fencing_version`;
- `lease_owner`, `lease_token`, `lease_expires_at`;
- `created_at`, `updated_at`, `completed_at`.

### 5.2 Audit

Append-only operation transition events:
- `event_id`, `operation_id`, `domain`, `action_code`;
- prior/resulting status;
- actor/evidence reference hashes;
- UTC timestamp;
- no bot token, invoice payload, raw chat, financial answers or unnecessary personal data.

### 5.3 Uniqueness and indexes

Candidate unique identity: `(domain, user_id, provider, operation_type, external_reference_hash)`.

Candidate indexes:
- operation status + lease expiry for bounded recovery scans;
- domain + status + updated_at for operator review;
- workflow_id for saga inspection.

These are logical candidates only. SQLite/PostgreSQL index syntax, NULL behavior, foreign keys, checks, collation, UUID representation and transaction semantics require an explicit parity review. Do not execute DDL from this plan.

## 6. Refund and cancellation sequence

### Refund

1. Under PAYMENT mutex, prepare-or-get the canonical refund operation and append its creation audit atomically.
2. Claim only PREPARED or approved RETRYABLE_FAILURE with expected status and fencing version.
3. Persist RUNNING and audit, then commit.
4. Call Telegram outside the DB transaction.
5. On explicit success, use a composed PAYMENT_FINALIZE + ExternalOperation scope to update payment/refund/event/review/chain state and operation SUCCEEDED + audit atomically.
6. On ambiguous result, persist UNKNOWN under the current lease if possible; if process crashed, lease expiry resolves conservatively to UNKNOWN.
7. Reconcile only from complete, exact Telegram evidence. If confirmed, run local finalization only. If provider history is incomplete or amount semantics unverified, keep UNKNOWN/NEEDS_REVIEW.
8. A later retry of local finalization must never call Telegram refund again.

### Auto-renew cancellation saga

1. Prepare/claim a separate cancellation operation for the exact initial subscription-chain identity.
2. Persist RUNNING, exit transaction, call Telegram.
3. Record success/UNKNOWN and synchronize local chain state atomically with the operation receipt.
4. Only after confirmed cancellation may the refund operation be prepared/claimed.
5. Both operations carry the same `workflow_id`, but distinct operation types and unique external identities.
6. If cancellation succeeds but refund preparation fails, preserve a durable partial state: auto-renew disabled; refund not initiated. Never auto-enable renewal.
7. If cancellation is UNKNOWN, stop; do not initiate refund until reconciled.

## 7. Owner decisions still required before implementation

G148 Option A is approved. The following are not approved by that selection:

- **O149-01 — canonical identity:** approve the candidate unique key and exact hash input/canonicalization for refund and cancellation.
- **O149-02 — saga correlation:** approve adding optional `workflow_id` to the envelope/record, or select a separate relation contract.
- **O149-03 — lease policy:** approve configurable lease duration derived from bounded provider timeout + safety margin; confirm expired RUNNING always becomes UNKNOWN and cannot be auto-reclaimed.
- **O149-04 — recovery authority:** approve which operator role may reconcile UNKNOWN and which exact evidence is sufficient; no automatic retry without verified no-effect evidence.
- **O149-05 — definitive provider outcomes:** approve the typed Telegram response classification after current aiogram/Telegram contract verification.
- **O149-06 — amount evidence:** confirm refund amount sign/representation before exact comparison; until then no amount normalization guess.
- **O149-07 — audit/retention:** approve minimal audit field set and retention/deletion interaction. No retention period is assumed; O-113 legal/owner decisions remain pending.
- **O149-08 — schema/migration:** approve exact DDL, migration IDs, schema version, constraints/indexes and backup/restore gates only after G34 and required decisions are closed.
- **O149-09 — source scope:** approve exact file list and each new module before any source edit.
- **O149-10 — tests:** approve test authoring separately; approve test execution separately and only within the timing/environment gates.
- **O149-11 — provider and production:** non-production Telegram integration, production API calls, deployment and real payments each remain separate explicit approvals.

## 8. Dependencies and stop conditions

| Dependency | Current status | Consequence |
|---|---|---|
| G34 lifecycle/procedure registry owner decision | pending | no operation journal DDL or lifecycle integration |
| O-113 retention/legal sign-off | pending | no final audit retention/purge policy |
| G106 composed UoW concrete implementation | design only | no proof that operation and payment finalization share one transaction |
| ExternalOperation concrete adapters | absent in reviewed branch | no runtime use of generic journal yet |
| PAYMENT repository/adapter | not established by reviewed contracts | no atomic payment+operation finalizer yet |
| G147 refund findings | open | refund path not production-ready |
| G140 amount semantics | sign/representation not yet verified in this plan | amount match remains fail-closed / review |
| Runtime tests and PostgreSQL parity | not run | no runtime readiness claim |
| GitHub Actions quota | exhausted until 2027-01-01 per current project record | do not run Actions early |

Stop immediately if source SHA changes, an adapter would open a second connection, migration requires touching production, data ownership is ambiguous, provider outcome is uncertain, or an approval boundary is reached.

## 9. Execution sequence after separate approvals

1. Freeze P0 contracts and resolve O149-01..07.
2. Close G34 and required retention/legal dependencies before schema work.
3. Obtain separate source approval for P1/P2/P3 exact files and separate schema/migration approval.
4. Implement generic operation repository and transaction manager before any refund caller uses it.
5. Prove transaction-bound Payment + ExternalOperation atomicity before refund finalization is migrated.
6. Author fake-provider SQLite contract tests after separate test-authoring approval.
7. Obtain explicit test-run approval; execute SQLite first, then isolated PostgreSQL test-branch tests.
8. Review all failures and static evidence; do not use production Telegram.
9. Obtain separate non-production provider integration approval.
10. Obtain legal/payment/security go/no-go and explicit production/deployment approval.

**Current conclusion:** Option A is selected, but no implementation or release gate is closed. The next actionable approval must be narrow: approve the P0 design decisions and exact P1 source scope only after the contract deltas are frozen. No production payment acceptance is permitted on the basis of this plan.
