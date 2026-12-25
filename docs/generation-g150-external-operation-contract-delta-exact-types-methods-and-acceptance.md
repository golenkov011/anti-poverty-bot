# G150 — ExternalOperation Contract Delta: Exact Types, Methods and Acceptance Rules

**Date:** 2026-12-23  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only contract specification; Option A direction approved, detailed contract and source changes not yet approved  
**Depends on:** G148 (Option A approved), G149, G106, G133, G139–G147  
**Scope:** generic ExternalOperation contracts needed before persistent SQLite/PostgreSQL adapters and payment refund integration

## 1. Purpose and boundary

G150 translates the approved Option A direction into concrete contract changes. It is a design specification only.

No source file, schema, database, migration, test, Telegram API, production, deployment, merge or PR workflow was changed or exercised. Existing restrictions remain:
- no production/main/Infrlo/Neon production changes;
- no GitHub Actions before 2027-01-01 without separate permission;
- no tests/compile without separate approval;
- G143 isolated SQLite test permission does not extend to G145/G150;
- no secrets, real Telegram payment calls or live refund operations;
- no schema or database operation without separate explicit approval.

## 2. Current contract facts

Exact current branch sources were re-read:

| File | Blob SHA | Observed contract |
|---|---|---|
| `external_operation.py` | `18ab2b92b7b81efc3832c8810d95fb812cead97a` | Envelope has PAYMENT domain, positive user_id, no generation_id, generic fingerprint, optional external_reference_hash; no workflow_id. |
| `external_operation_repository.py` | `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0` | UoW supports insert by operation_id, claim/CAS, transitions, audit and scans; no lookup/prepare by canonical business identity. |
| `external_operation_coordinator.py` | `6cfc0eb0027c28ee43996a2698cce61a9c0679f0` | Every public operation opens repository.unit_of_work(); prepare inserts a new UUID; no caller-owned UoW composition. Default lease is 2 minutes. |
| `generation_models.py` | `d81ae490e2e7f8b9386bd45042cf7b33520f96e4` | GenerationOperationFingerprint is a validated SHA-256 wrapper; build_operation_fingerprint() requires generation_id and is not suitable for PAYMENT. |
| `readiness_contracts.py` | `bd89c4912c9fbad657c28d7c75c32f3a10ee1b5d` | Readiness DTO and Protocol exist; no concrete adapter. |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | Backend connection and context ownership are currently storage-module concerns. |
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | Payment/refund SQL remains independent of ExternalOperation. |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | Provider calls and payment handlers remain in existing flow. |

Consequences:
1. PAYMENT identity cannot use the current generation fingerprint builder without inventing a generation.
2. Current prepare() is not idempotent by business identity.
3. Current coordinator cannot join a transaction already opened by a payment use case.
4. Current boolean `evidence_verified` parameter is a weak trust boundary unless only an evidence-verifying application service can construct the call.
5. The 2-minute default is not an approved operational lease policy and must not be copied blindly to Telegram calls.

## 3. Exact domain model delta

### 3.1 Preserve existing public types

Retain:
- `ExternalOperationDomain`;
- `ExternalOperationStatus`;
- `ExternalOperationEnvelope`;
- `ExternalOperationRecord`;
- `ExternalOperationAuditEvent`;
- `ExternalOperationLease`;
- existing pure state transition functions, subject to the corrections below.

Do not rename or duplicate existing DTOs merely to create a new architecture layer.

### 3.2 Add canonical business identity

Introduce one immutable value object, candidate name `ExternalOperationIdentity`, with exactly:

| Field | Type | Rule |
|---|---|---|
| domain | ExternalOperationDomain | required |
| user_id | positive int | required for PAYMENT and PRODUCT |
| provider | str | normalized lowercase token; bounded |
| operation_type | str | normalized lowercase token; bounded |
| external_reference_hash | lowercase SHA-256 hex | required for PAYMENT external effects |
| fingerprint | GenerationOperationFingerprint | digest of stable non-secret request semantics |

Identity semantics:
- identity key is `(domain, user_id, provider, operation_type, external_reference_hash)`;
- fingerprint is not part of the unique key; it is compared after identity lookup to detect idempotency-key reuse with different semantics;
- same identity + same fingerprint returns the already-existing operation unchanged;
- same identity + different fingerprint raises a typed `ExternalOperationIdentityConflict`; never silently overwrite;
- different user_id must never resolve to the same user's operation;
- operation_id remains an internal record UUID, not the idempotency key;
- payment charge/chain raw identifiers must not be placed in generic audit fields; hash them with a versioned canonicalization procedure.

For Telegram refund, the reference hash represents the exact original charge identity. For auto-renew cancellation, it represents the exact chain's stable initial-charge identity, not a mutable latest charge. The provider namespace is `telegram`.

Do not make `external_reference_hash` optional for PAYMENT operation types that perform an external effect. Existing PRODUCT and OPERATIONAL compatibility behavior remains unchanged unless separate caller audit justifies an additive constraint.

### 3.3 Add saga correlation without merging operations

Add optional `workflow_id: UUID | None` to the envelope/record contract, subject to owner approval.

- The cancellation and refund operations have distinct operation_type and distinct external_reference_hash values.
- Both may share one workflow_id to correlate the saga.
- workflow_id is not a uniqueness key and does not authorize either operation.
- workflow_id must not contain user or payment data.
- No parent record is required in the first slice if the two operations plus explicit correlation and durable partial-state projection can represent the saga. If this is insufficient, stop and return for a separate decision rather than quietly inventing a parent table.

### 3.4 Fingerprint construction

Add a PAYMENT-specific pure builder, candidate `build_payment_operation_fingerprint()`, using the existing SHA-256 value type.

Allowed canonical inputs:
- schema/version marker;
- domain;
- positive user_id;
- provider;
- operation_type;
- external_reference_hash;
- immutable, non-secret operation parameters from a strict scalar allowlist.

Forbidden inputs:
- raw Telegram charge IDs;
- invoice payloads;
- bot token/API credentials;
- financial answers, chat text, prompts, personal messages;
- mutable subscription expiry or current entitlement state;
- process/worker IDs or timestamps that change on retry.

Canonical serialization must be deterministic (UTF-8, sorted keys, compact JSON, explicit version). The helper must reject unknown keys and unsupported value types. It must not call the generation-specific builder or create a synthetic generation_id.

## 4. Exact repository/UoW method delta

### 4.1 Add canonical lookup and idempotent prepare

Add to `ExternalOperationUnitOfWork`:

```python
def get_operation_by_identity(
    self, identity: ExternalOperationIdentity
) -> ExternalOperationRecord | None: ...

def insert_operation_if_absent(
    self,
    record: ExternalOperationRecord,
    *,
    identity: ExternalOperationIdentity,
    audit_event: ExternalOperationAuditEvent,
) -> tuple[ExternalOperationRecord, bool]: ...
```

Contract:
- both execute in caller-owned transaction;
- unique constraint is final arbiter under concurrent insert;
- SQLite and PostgreSQL must return the same canonical row after a duplicate race;
- boolean is True only for a newly inserted record;
- False means existing same-identity/same-fingerprint record returned;
- same identity/different fingerprint raises typed conflict;
- creation audit is inserted only with the first record;
- no duplicate `operation_prepared` audit is appended for idempotent replays;
- no nested connection, implicit commit or DDL.

The existing `insert_operation()` can remain temporarily for legacy callers, but PAYMENT application services must use idempotent prepare.

### 4.2 Transaction-bound coordinator

Keep `ExternalOperationCoordinator` as the application state-machine facade, but split transaction ownership from state transitions.

Candidate API:

```python
class ExternalOperationCoordinator:
    def prepare_in(
        self,
        uow: ExternalOperationUnitOfWork,
        envelope: ExternalOperationEnvelope,
        *,
        identity: ExternalOperationIdentity,
        actor_ref_hash: str | None,
    ) -> ExternalOperationRecord: ...

    def claim_in(
        self,
        uow: ExternalOperationUnitOfWork,
        operation_id: UUID,
        *,
        owner_id: str,
        actor_ref_hash: str | None,
    ) -> tuple[ExternalOperationRecord, ExternalOperationLease]: ...

    def transition_in(
        self,
        uow: ExternalOperationUnitOfWork,
        operation_id: UUID,
        *,
        target: ExternalOperationStatus,
        lease: ExternalOperationLease,
        actor_ref_hash: str | None,
    ) -> ExternalOperationRecord: ...

    def expire_lease_in(
        self,
        uow: ExternalOperationUnitOfWork,
        operation_id: UUID,
        *,
        actor_ref_hash: str | None,
    ) -> ExternalOperationRecord: ...
```

These methods:
- never open/close/commit/rollback a UoW;
- never perform network I/O;
- append audit in the same supplied transaction as the state mutation;
- require exact rowcount/CAS/fencing;
- use payment lock order already defined by G106;
- do not expose raw connection.

Existing standalone methods may remain compatibility wrappers that open a dedicated purpose-bound UoW and call the `*_in` method. They must not be used from a composed transaction and nested UoW must be rejected.

### 4.3 Reconciliation trust boundary

Do not let arbitrary handler code call reconciliation with a caller-supplied boolean as the only evidence.

Replace or wrap `evidence_verified: bool` with an immutable typed `ExternalOperationReconciliationEvidence` constructed only by the provider-evidence verification service. Minimum fields:
- operation_id;
- evidence_kind from a closed allowlist;
- evidence_ref_hash;
- observed_at (timezone-aware);
- completeness marker for provider history;
- exact matched identity digest;
- verified outcome: `effect_confirmed` or `effect_not_performed`.

Rules:
- `effect_confirmed` may transition UNKNOWN/NEEDS_REVIEW to SUCCEEDED after matching exact charge/recipient/amount contract.
- `effect_not_performed` may transition to RETRYABLE_FAILURE only when authoritative history is complete for the relevant query window and the provider contract proves the effect did not occur.
- incomplete history, missing amount, ambiguous recipient, unsupported response or provider outage remains UNKNOWN/NEEDS_REVIEW.
- evidence object must not contain raw charge ID, transaction payload or secrets.
- a human operator approval is not a substitute for provider evidence; operator identity is recorded separately as actor_ref_hash.

### 4.4 Lease policy and expiry

The existing state machine already makes UNKNOWN non-claimable automatically. Preserve this invariant.

Contract:
- lease duration is injected configuration, not a silent code default for production;
- lease expiry is not proof the provider call failed;
- expired CLAIMED with no provider call started may be safely released only if durable evidence proves `RUNNING` was never entered;
- expired RUNNING becomes UNKNOWN;
- no stale lease is renewed by an old fencing token;
- reclaim after UNKNOWN requires typed reconciliation evidence and a transition to RETRYABLE_FAILURE;
- every claim increments fencing_version; every mutation checks status + token + fencing_version;
- time is UTC-aware and comparisons use one injected clock.
  
The precise lease duration remains unresolved until provider timeout bounds and retry policy are verified. Do not retain the current two-minute default as an approved value.

## 5. TransactionManager and capability contract

G106 is the controlling design. G150 narrows its required first slice.

Candidate contracts in `transaction_uow.py`:

```python
class TransactionPurpose(StrEnum):
    PAYMENT_OPERATION_PREPARE = "payment_operation_prepare"
    PAYMENT_OPERATION_CLAIM = "payment_operation_claim"
    PAYMENT_OPERATION_FINALIZE = "payment_operation_finalize"
    PAYMENT_OPERATION_RECONCILE = "payment_operation_reconcile"

class TransactionManager(Protocol):
    def unit_of_work(
        self, *, purpose: TransactionPurpose, write: bool
    ) -> AbstractContextManager[ComposedUnitOfWork]: ...

class ComposedUnitOfWork(Protocol):
    @property
    def purpose(self) -> TransactionPurpose: ...
    def require_payment(self) -> PaymentUnitOfWork: ...
    def require_external_operations(self) -> ExternalOperationUnitOfWork: ...
```

Contract:
- TransactionManager is the sole connection/transaction owner for composed payment use cases.
- one UoW = one physical connection, one DB transaction, one commit or rollback;
- transaction-bound repository views receive the same connection internally; raw connection is never returned to application handlers;
- require_* returns views and does not open another transaction;
- capability availability is purpose-bound; unsupported access fails before SQL;
- read-only UoW exposes no mutating methods;
- no nested UoW or implicit joining;
- no network I/O or waiting for user inside a transaction;
- lock order is payment mutex → exact operation/payment rows, consistent with G106;
- payment transaction never acquires lifecycle/generation locks.

No concrete adapter or module is created by this document.

## 6. Audit and notification contracts

Existing audit DTO fields are sufficient for the first payment slice only if:
- every transition has a unique event_id;
- audit insert and state mutation are atomic;
- duplicate event_id with identical content is idempotent; different content conflicts;
- operation creation audit is not duplicated on prepare replay;
- evidence and actor references are hashes;
- timestamps are aware UTC;
- no raw charge IDs, user content, secrets or financial data are stored in generic audit.

Notification/outbox records are not a substitute for operation state. If operator/user notification is required, use the existing notification DTO only after its recipient and retry semantics are separately specified. No new notification delivery is included in G150.

Retention and deletion are unresolved. Do not implement indefinite append-only retention; append-only means immutable during the approved retention window. O-113 decisions remain a release dependency.

## 7. Exact payment application behavior

### 7.1 Refund

1. Build canonical identity from PAYMENT/user/provider/refund operation type/exact original charge hash.
2. In one PAYMENT_OPERATION_PREPARE UoW, prepare-or-get the operation and append creation audit once.
3. In a separate PAYMENT_OPERATION_CLAIM UoW, acquire lease/fence and persist CLAIMED then RUNNING before provider call.
4. Exit transaction and call Telegram exactly once for this claimed attempt.
5. On explicit confirmed success, open PAYMENT_OPERATION_FINALIZE UoW and atomically:
   - update exact payment/refund row;
   - update only related event/review/inbox state;
   - preserve later entitlement if an older charge is refunded;
   - transition operation to SUCCEEDED with exact lease/fence;
   - append audit.
6. On ambiguous result, persist UNKNOWN if current lease remains valid; if process dies, expiry moves RUNNING to UNKNOWN.
7. Reconciliation of confirmed refund performs only local finalization; it never repeats Telegram refund.
8. Retry is permitted only after verified effect_not_performed evidence transitions operation to RETRYABLE_FAILURE.

### 7.2 Auto-renew cancellation

Use separate operation identity for the exact subscription chain. The cancellation call is a separate external effect with its own lease, outcome and audit. Only after confirmed cancellation and local chain synchronization may the refund operation proceed. Both records may share workflow_id. Cancellation success is not undone if refund later fails.

## 8. Backend parity requirements

Both SQLite and PostgreSQL implementations must satisfy the same observable contract:
- unique identity under concurrent prepare;
- same fingerprint returns same operation;
- fingerprint mismatch conflicts;
- atomic operation + audit;
- exact CAS/rowcount;
- monotonic fencing;
- no stale owner mutation;
- expired RUNNING becomes UNKNOWN;
- typed reconciliation gates retry;
- composed Payment + ExternalOperation views share one connection/transaction;
- rollback leaves neither partial state nor audit;
- bounded ordered recovery scans;
- read-only readiness never writes;
- migration is external to startup and explicit.

SQLite locking details and PostgreSQL row-lock/isolation behavior must be documented and tested separately. Do not assume the same SQL primitive exists on both backends; prove the same behavior.

## 9. G150 acceptance matrix

| ID | Acceptance condition | Evidence required |
|---|---|---|
| G150-01 | PAYMENT identity requires no generation_id | Pure contract cases |
| G150-02 | Same identity/same fingerprint returns one operation | SQLite + PostgreSQL concurrent prepare |
| G150-03 | Same identity/different fingerprint conflicts | Both backends |
| G150-04 | Different users cannot resolve one another's operation | Repository contract |
| G150-05 | Duplicate prepare writes one creation audit | Transactional audit test |
| G150-06 | Caller-owned UoW is reused; no nested UoW | TransactionManager contract |
| G150-07 | Payment + ExternalOperation finalization is one transaction | Commit/rollback failure injection |
| G150-08 | Every mutation checks status/token/fence and rowcount | Stale worker tests |
| G150-09 | Expired RUNNING becomes UNKNOWN | Clock-controlled state/repository test |
| G150-10 | UNKNOWN cannot be claimed automatically | State-machine test |
| G150-11 | Retry requires typed complete evidence of no effect | Evidence-verifier tests |
| G150-12 | Refund success + local DB failure never repeats provider call | Crash/recovery test |
| G150-13 | Provider call occurs outside transaction | Fake gateway boundary test |
| G150-14 | SQLite/PostgreSQL behavior matches | Backend contract suite |
| G150-15 | Readiness is read-only and fail-closed | SQL spy/permission tests |
| G150-16 | Retention and deletion policy is enforced | Approved policy + integration test |

No tests are claimed as authored, run or passed.

## 10. Unresolved owner decisions before source approval

Option A is already approved. These details are not:

- **O150-01:** approve canonical identity tuple and exact canonicalization/versioning for external_reference_hash.
- **O150-02:** approve PAYMENT fingerprint input allowlist and fingerprint version.
- **O150-03:** approve optional workflow_id field and whether it is persisted on envelope/record or via a generic relation.
- **O150-04:** approve typed reconciliation evidence and complete-history requirement.
- **O150-05:** approve expired CLAIMED vs expired RUNNING distinction and no automatic reclaim of UNKNOWN.
- **O150-06:** approve lease configuration policy after actual Telegram timeout behavior is verified; duration itself remains unset.
- **O150-07:** approve TransactionPurpose list and exact Payment/ExternalOperation capability matrix.
- **O150-08:** approve minimal audit field set subject to O-113 retention/deletion sign-off.
- **O150-09:** approve exact source scope for P0/P1 separately from schema/migration scope.
- **O150-10:** approve test authoring and test execution separately.

No DDL or schema proposal is elevated to approved status here. G34 and O-113 dependencies remain open.

## 11. Recommended next step

Prepare G151 as a decision-only packet for O150-01..08, including concrete canonicalization examples that use synthetic identifiers only, a lease decision table, reconciliation evidence matrix, and purpose/capability matrix. After those decisions, prepare a final source delta list with exact line-level scope and approval boundaries.

**Current status:** Option A architecture selected; contract deltas specified but not implemented. Refund remains not production-ready. No source, tests, compile, Actions, DB, Telegram API, production, deployment, merge or PR workflow actions were performed.
