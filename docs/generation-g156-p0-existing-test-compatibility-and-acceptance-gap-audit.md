# G156 — P0 Existing-Test Compatibility and Acceptance-Gap Audit

**Date:** 2026-12-23  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only static audit; no tests authored, changed or executed  
**Depends on:** G153–G155 and the current P0 source-contract changes

## 1. Purpose and scope

G156 checks whether the existing external-operation test suite still matches the P0 source contracts now present on the working branch. It also maps the missing acceptance evidence required before P0 can be considered verified.

This audit is static. It does not import Python modules, compile files, run pytest, invoke GitHub Actions, connect to a database, or call Telegram.

## 2. Exact branch baseline

All files below were fetched from the exact working branch during this audit. Any subsequent edit invalidates the corresponding SHA and requires a fresh review.

| File | Blob SHA | Lines |
|---|---|---:|
| `external_operation.py` | `d7afd92a65e29467398a275a87151cdcceb94f18` | 823 |
| `external_operation_repository.py` | `867adee80fe546f68f925e91ed4a977c47937eb0` | 324 |
| `external_operation_coordinator.py` | `faa62ff875b5e3b972dd9346408c81e161e06ba3` | 537 |
| `external_operation_contract_fakes.py` | `1ea53c670a4b769ef6de7f97401324fbd663fb1c` | 253 |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` | 195 |
| `readiness_contracts.py` | `a52a0c144ca6f36995bcb69e3124796a7786a913` | 184 |
| `tests/test_external_operation.py` | `367b6ca3c9205131fc60cf403c4d31f68c7321e7` | 348 |
| `tests/test_external_operation_repository.py` | `5461e20a2623e3a5c3da58de28f86da615f3634a` | 124 |
| `tests/test_external_operation_coordinator.py` | `dfda4d71b170f67bd9ee2680604636b57a868a82` | 156 |
| `tests/test_external_operation_contract_harness.py` | `afa6f20a43983f091ee9607afd9d78610ef7e56f` | 265 |
| `docs/generation-g155-external-operation-p0-p1-exact-source-delta-and-approval-packet.md` | `e4520d9541159bcf9f14c77607e426a3e9505a0d` | 234 |

The four existing test modules contain 47 test functions in total (19 + 9 + 9 + 10). This is a source inventory only; none is represented as passing.

## 3. Compatibility findings

### G156-F01 — HIGH: pure reconciliation tests use the removed boolean trust API

`tests/test_external_operation.py` still calls `reconcile_external_operation(..., evidence_verified=True|False, target=...)`.

The current pure function requires a `VerifiedExternalOperationEvidence` object and derives the target state from its typed outcome. The old boolean and caller-selected target are no longer part of the current function signature.

Affected existing tests include:
- `test_unknown_requires_verified_reconciliation_before_retry`;
- `test_reconciliation_success_is_explicit_and_terminal`.

Required repair when test authoring is approved: construct evidence only through the supported trusted verifier boundary; assert EFFECT_CONFIRMED → SUCCEEDED and complete EFFECT_ABSENT → RETRYABLE_FAILURE; assert incomplete, mismatched and untrusted evidence is rejected. Do not add a test-only public evidence issuer.

### G156-F02 — HIGH: PAYMENT envelope fixtures omit the now-required reference identity

The helper in `tests/test_external_operation.py` builds PAYMENT envelopes with no versioned external-reference digest. Current P0 validation requires a canonical reference digest for PAYMENT external-effect operations.

Affected test:
- `test_payment_envelope_is_not_generation_scoped`.

Required repair: supply a deterministic synthetic typed provider reference and versioned HMAC digest using test-only key material. Keep the fixture synthetic; never use a real Telegram charge ID or production key.

### G156-F03 — HIGH: coordinator tests instantiate a constructor that no longer exists

`tests/test_external_operation_coordinator.py` and `tests/test_external_operation_contract_harness.py` instantiate `ExternalOperationCoordinator(repository, clock=...)`, sometimes with `lease_duration=...`.

The current constructor requires an explicit `lease_policy(domain, operation_type)`; there is no implicit two-minute default and no `lease_duration` constructor argument.

Affected tests:
- coordinator clock, lease duration, payment lock, prepare and closing-generation cases;
- contract harness prepare/claim/run/finish, stale-fence and expiry cases.

Required repair: inject deterministic per-domain/per-operation policies in tests, including zero/negative/non-`timedelta` rejection and policy selection for each operation type.

### G156-F04 — HIGH: coordinator harness expects the old expiry/reconciliation surface

The current coordinator exposes separate `expire_claimed_in` and `expire_running_in`, plus typed `reconcile_in`. Existing harness calls `expire_lease` and passes `evidence_verified=True` and `evidence_ref_hash`.

Required repair: test expired CLAIMED with a verifier-issued/durable `ClaimNotStartedProof` and exact token/fence CAS; separately test expired RUNNING → UNKNOWN; use typed complete reconciliation evidence. UNKNOWN must not enter a due/automatic claim path.

### G156-F05 — HIGH: in-memory fake implements the previous repository protocol

`external_operation_contract_fakes.py` still implements:
- `expire_operation_lease` rather than separate `release_expired_claimed_operation` and `expire_running_operation`;
- `reconcile_unknown(..., evidence_ref_hash=...)` and internally manufactures trust through `evidence_verified=True`;
- no canonical identity alias index, `insert_operation_if_absent`, alias registration or identity-conflict behavior.

This fake cannot validate the new P0 repository contract. It must be updated under a separately approved test-authoring scope, or replaced with a purpose-built fake that implements the current Protocol exactly. It must not be presented as evidence of database concurrency or SQLite/PostgreSQL isolation.

### G156-F06 — HIGH: payment coordinator fixture conflicts with mandatory identity aliases

The old coordinator test expects PAYMENT `prepare()` to succeed without `identity_aliases`. Current P0 intentionally rejects PAYMENT prepare unless the caller supplies the complete dual-read HMAC alias set. The test fake also does not implement `insert_operation_if_absent` or audited alias registration.

Required repair: add tests for one and multiple valid key-version aliases, missing primary alias, duplicate alias, alias belonging to another user/provider/operation type, alias collision, same identity/same fingerprint, same identity/different fingerprint, and concurrent prepare semantics at the adapter layer.

### G156-F07 — MEDIUM: repository DTO tests remain useful but do not cover the new repository behavior

The nine existing tests in `tests/test_external_operation_repository.py` cover scan bounds, lease DTOs, audit redaction, notification validation and timezone awareness. These are still relevant as DTO-level checks, but they do not cover:
- prepare-or-get atomicity;
- alias lookup and rotation;
- alias uniqueness/collision;
- typed identity conflict;
- separate CLAIMED/RUNNING CAS;
- typed evidence persistence;
- audit rollback with state transition;
- immutable workflow correlation.

### G156-F08 — HIGH: no tests exercise the new transaction capability contracts

There are no current tests for `transaction_uow.py`:
- Payment UoW purpose allowlist;
- rejection of READINESS as a writable Payment purpose;
- readiness surface exposing no mutation capability;
- one transaction/one connection composition contract;
- no nested UoW when coordinator `*_in` methods are called;
- Product capability isolation from Payment capability.

### G156-F09 — MEDIUM: readiness model tests are absent

There are no current tests for the new readiness DTO and its cross-field invariants. At minimum, test matching schema version + no missing components for READY; mismatched versions or missing components rejected for READY; bounded identifiers; and explicit NOT_READY/UNKNOWN states.

## 4. P0 acceptance test plan

The following cases are proposed for a new/updated deterministic unit and contract suite. They are not yet authored or executed.

| Group | Acceptance cases |
|---|---|
| Identity/HMAC | deterministic canonical digest; provider/reference-kind separation; invalid key length; unsupported algorithm version; key-version separation; no raw reference persisted; dual-read lookup across old/new key versions |
| Prepare/idempotency | same identity + same fingerprint returns same operation; same identity + different fingerprint conflicts; aliases cannot map to two operations; concurrent old/new key prepare creates one operation; workflow_id mismatch conflicts and cannot be rewritten |
| Fingerprint | schema version included in canonical bytes; allowlist enforced; unknown keys/types rejected; mutable, personal, financial, provider-reference and unverified amount fields rejected |
| Evidence boundary | only verifier-issued evidence accepted; exact operation/provider/digest match; complete pagination required; incomplete/missing/mismatched evidence stays UNKNOWN/NEEDS_REVIEW; exact confirmed effect finalizes locally; authoritative complete absence permits retry |
| Lease/fencing | CLAIMED → RUNNING only; expired CLAIMED release requires durable proof and exact status/token/fence; expired RUNNING → UNKNOWN; UNKNOWN never auto-claimed; stale owner/token/fence cannot renew, finish or reconcile |
| Transaction composition | all `*_in` methods use caller UoW without opening another; audit and state transition are atomic; exception rolls back both; Payment and operation capability share one composed UoW; no provider call inside UoW |
| Readiness | READY cross-field consistency; read-only capability has no mutators; READINESS + write rejected before SQL; SQL-spy proves no DDL/DML |
| Compatibility | PRODUCT requires exact immutable generation context; PAYMENT has no generation_id; payment lock and generation lock never combined; existing non-PAYMENT behavior preserved |

Important evidence boundary: unit tests with in-memory fakes prove only pure/application semantics. They cannot establish uniqueness under concurrent connections, transaction isolation, rollback behavior or SQLite/PostgreSQL parity. Those require P1 adapters, approved schema/migrations and separately approved integration tests.

## 5. Recommended test file organization

After explicit test-authoring approval:
1. Update `tests/test_external_operation.py` to match current pure model signatures and typed evidence.
2. Update `tests/test_external_operation_coordinator.py` for explicit lease policy, *_in methods, HMAC alias preparation and split expiry.
3. Replace/update `external_operation_contract_fakes.py` and `tests/test_external_operation_contract_harness.py` to implement the exact current repository Protocol.
4. Extend `tests/test_external_operation_repository.py` for identity aliases, atomic prepare-or-get and CAS semantics.
5. Add `tests/test_transaction_uow_contracts.py` for purpose/capability separation and read-only readiness.
6. Add `tests/test_readiness_contracts.py` for DTO invariants.

Do not add PostgreSQL/SQLite integration claims until concrete adapters and migration artifacts have separately passed review.

## 6. Required approvals and exclusions

G156 authorizes no test-file or source-file changes. To proceed, request a separate, narrow approval for **test authoring only** covering:
- the four existing test modules listed above;
- `external_operation_contract_fakes.py`;
- new `tests/test_transaction_uow_contracts.py`;
- new `tests/test_readiness_contracts.py`.

This does not authorize:
- executing pytest or compile;
- GitHub Actions (the existing restriction before 2027-01-01 remains);
- database/schema/migration changes;
- Telegram calls or live payment/refund/cancellation;
- production, deployment, merge or PR workflow changes.

Test execution requires its own separate approval after test authoring and static review.

## 7. Conclusion

The current P0 source-contract changes have not yet been matched by the existing tests. The most important incompatibilities are the removed boolean reconciliation API, mandatory PAYMENT HMAC identity aliases, explicit lease policy, split CLAIMED/RUNNING expiry, and the outdated in-memory repository fake.

The next safe step is to obtain test-authoring approval, update the deterministic test/fake layer, then perform a static test-to-contract review. Runtime execution remains a separate gate.
