# G156 — P0 post-test static contract review and P1 entry gates

Date: 2026-12-23  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Scope: read-only review of the five approved P0 source modules and the seven P0 test files after the local test run. Documentation only.

## 1. Evidence reviewed

The reviewed source modules are:

- `external_operation.py`
- `external_operation_repository.py`
- `external_operation_coordinator.py`
- `transaction_uow.py`
- `readiness_contracts.py`

The reviewed test layer comprises the in-memory contract fake and six test modules:

- `external_operation_contract_fakes.py`
- `tests/test_external_operation.py`
- `tests/test_external_operation_repository.py`
- `tests/test_external_operation_coordinator.py`
- `tests/test_external_operation_contract_harness.py`
- `tests/test_transaction_uow_contracts.py`
- `tests/test_readiness_contracts.py`

After the narrowly approved fixture correction in `tests/test_external_operation_coordinator.py`, the same seven test files were run locally: **64 passed, 0 failed**. This is evidence for the in-memory contract tests only. No compile, database adapter, SQLite/PostgreSQL integration, concurrency against a real database, Telegram API, Actions, production, or deployment verification was performed.

## 2. P0 contract strengths confirmed by static inspection

1. PAYMENT envelopes require a versioned external-reference digest and cannot carry a product generation ID.
2. PAYMENT fingerprint construction has an explicit safe-field allowlist and rejects free-form values.
3. HMAC aliases carry algorithm/key-version metadata; coordinator validation requires the current envelope alias and rejects aliases from a different domain/user/provider/operation type.
4. The coordinator requires an explicit lease policy; it has no implicit production lease duration.
5. The state model distinguishes CLAIMED from RUNNING. An expired RUNNING operation becomes UNKNOWN; CLAIMED release requires a proof object.
6. State mutation methods use expected status, lease token and fencing version in their persistence contract; the contract requires exact CAS/rowcount semantics and atomic audit append.
7. Caller-owned `*_in` coordinator methods allow payment and external-operation writes to share one UoW without opening a nested transaction.
8. Payment UoW capability is narrower than the full product/operational UoW; readiness has a separate read-only query surface.
9. Readiness DTOs reject READY when the observed version differs from the expected version or required components are missing.

These are contract and static-review findings, not proof that a future adapter implements them correctly.

## 3. P1 entry blockers and required boundaries

### G156-F01 — Evidence issuer is not yet a real trust boundary (HIGH)

`external_operation.py` uses module-private sentinels and private factory functions to construct `VerifiedExternalOperationEvidence` and `ClaimNotStartedProof`. The current tests directly import and call `_issue_claim_not_started_proof`. In Python, underscore naming and an object sentinel prevent accidental construction through the ordinary public API, but they do not establish an authorization boundary against other application modules.

Required before production integration:

- Define a dedicated trusted provider-history verifier interface/service. It alone may issue reconciliation evidence after checking exact provider, external reference, query scope, complete pagination/history and authoritative outcome.
- Define a repository/worker-owned pre-invocation proof interface. It may issue a claim-not-started proof only from durable evidence that the provider invocation did not begin for the exact operation, lease token and fence.
- Do not expose either issuance helper to general handlers, user-facing code, or arbitrary callers.
- Add negative tests proving ordinary application services cannot resolve UNKNOWN or release CLAIMED by constructing lookalike DTOs or invoking an untrusted adapter path.
- Keep the current limitation explicit until these trusted components exist.

### G156-F02 — No concrete persistence or transaction adapter exists (HIGH)

The reviewed modules define Protocols and pure coordination logic. They do not provide SQLite/PostgreSQL implementations, schema, constraints, transaction manager, connection ownership, or actual commit/rollback behavior.

Required for P1:

- Implement one connection/transaction per UoW and one commit or rollback owner.
- Implement uniqueness for canonical aliases and operation identity, exact operation row locking/CAS, fencing checks, append-only audit and atomic outbox writes.
- Ensure all mutations and audit rows are in the same transaction.
- Ensure no DDL or implicit schema mutation occurs during ordinary UoW startup.
- Implement SQLite and PostgreSQL parity, including race and rollback tests.
- Keep readiness queries genuinely read-only and separate from write-capable UoWs.

### G156-F03 — Payment capability is a composition contract, not yet a working payment repository (HIGH)

`PaymentComposedUnitOfWork` exposes a payment capability and a restricted ExternalOperation capability, but no concrete Payment capability implementation or TransactionManager exists in the reviewed P0 scope.

Required before payment integration:

- Define the exact payment repository methods needed by the approved payment finalizer, refund and cancellation workflows.
- Prove those methods and ExternalOperation state/audit writes share the same transaction and lock ordering.
- Preserve the separate payment lock; do not acquire a product-generation lock for PAYMENT.
- Keep Telegram/network calls outside the transaction and persist intent/operation state before the call.

### G156-F04 — Runtime guarantees remain unverified (HIGH)

The passing tests use an in-memory fake. They do not prove SQL uniqueness, concurrent claims, transaction isolation, rollback after partial writes, process interruption, stale worker fencing, or SQLite/PostgreSQL behavioral parity.

Required acceptance evidence:

- Two-worker concurrent prepare/claim tests against each real adapter.
- Stale lease/fencing tests with competing transactions.
- Failure injection between operation mutation and audit append, proving rollback of both.
- Failure injection during alias registration and outbox enqueue.
- Process-crash/restart recovery for CLAIMED, RUNNING, UNKNOWN and NEEDS_REVIEW.
- Full migration/readiness and recovery evidence before any production switch.

### G156-F05 — General readiness DTO has a weaker READY invariant (MEDIUM)

`SchemaReadinessReport` validates that fields are well-formed but does not itself require matching expected/observed versions or an empty pending-migration list when status is READY. `ExternalOperationSchemaReadiness` does enforce matching versions and no missing components.

Decision for P1: either strengthen the general DTO's READY invariant consistently, or document that only context-specific readiness DTOs are authoritative for release gating. Do not treat a generic READY value as a release approval until this is resolved.

## 4. P1 sequencing recommendation

1. Freeze P0 contracts; do not widen them while adapters are being built.
2. Define trusted verifier and pre-invocation proof boundaries (F01).
3. Specify the concrete payment capability and transaction ownership matrix (F03).
4. Implement SQLite adapter and its transaction/fencing/audit invariants.
5. Implement PostgreSQL adapter with equivalent constraints and semantics.
6. Add real-adapter concurrency, rollback, crash-recovery and parity tests (F02/F04).
7. Implement read-only schema readiness and migration receipts; resolve F05.
8. Only after owner/legal approvals and all evidence gates are closed, plan payment workflow integration. This document does not authorize schema changes, migrations, tests beyond the already approved scope, Telegram calls, production changes, deployment, merge or PR workflow changes.

## 5. Status

- P0 source contract: implemented; local in-memory tests pass.
- Concrete adapters: not implemented.
- Schema/migrations: not implemented or inspected.
- Trusted provider-history verifier: not implemented.
- Durable claim-not-started proof issuer: not implemented.
- Real database/concurrency/rollback verification: not performed.
- Production/payment readiness: **NOT ESTABLISHED**.

This document is a static review and P1 planning artifact only.
