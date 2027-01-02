# G152 — ExternalOperation Contract Consistency and Hidden-Blocker Review

**Date:** 2026-12-23  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Type:** documentation-only static consistency review  
**Status:** review completed; owner decisions O150-01..08 remain pending; no source/schema/test authorization

## 1. Purpose and scope

G152 checks whether the approved Option A direction and the proposed contracts in G148–G151 are internally consistent with the exact current branch sources. It focuses on hidden implementation blockers that should be resolved before P0 source-contract approval.

This review is static. It does not execute Python, compile, run tests, inspect or modify a database, call Telegram, run Actions, change production, deploy, merge, or alter PR workflow.

## 2. Exact source baseline re-read

Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`

| Artifact | Current blob SHA |
|---|---|
| `docs/generation-g148-refund-operation-persistence-and-recovery-decision-packet.md` | `d7f344999f8cd6b5ad8c3b68b5a14a8973ba5b2a` |
| `docs/generation-g149-external-operation-option-a-exact-implementation-plan.md` | `4adeaa29c7ddcbab746d9ee11b700cf6adff10e7` |
| `docs/generation-g150-external-operation-contract-delta-exact-types-methods-and-acceptance.md` | `34e83afdaded8ca73a0f3a5040c91afeabe2b9dc` |
| `docs/generation-g151-external-operation-owner-decisions-identity-recovery-transaction-audit.md` | `62a01bf3b301fe3f9afe1757a3527038bbf16f07` |
| `external_operation.py` | `18ab2b92b7b81efc3832c8810d95fb812cead97a` |
| `external_operation_repository.py` | `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0` |
| `external_operation_coordinator.py` | `6cfc0eb0027c28ee43996a2698cce61a9c0679f0` |
| `generation_models.py` | `d81ae490e2e7f8b9386bd45042cf7b33520f96e4` |

No file was modified during this review.

## 3. Findings requiring contract clarification

### G152-F01 — HMAC key rotation can break canonical deduplication

**Severity:** HIGH — identity correctness and duplicate external-effect prevention.

G151 recommends a versioned HMAC-SHA-256 external-reference digest and storing a key-version identifier. G150 defines the unique identity tuple using `external_reference_hash`, but does not define how key version participates in lookup or uniqueness.

If a deployment switches from key K1 to K2, the same provider reference produces different digests. A lookup performed only with the current K2 digest will not find an existing K1 operation. If key version is added to the unique key, it can explicitly permit two rows for the same real-world effect. If it is not represented or considered during lookup, historical resolution is ambiguous.

**Required resolution before P0 freeze:**
1. Define a stable identity-index strategy for the full lifetime of an operation and its approved retention period.
2. Define lookup behavior during key rotation, including all still-valid historical key versions or a stable dedicated index key.
3. Ensure rotation cannot create a second executable operation for an already-known provider effect.
4. Keep key material outside source, repository records and audit. Do not request or expose secrets in chat.
5. Specify migration/alias behavior before schema approval; do not silently rewrite hashes.

G152 does not choose the key-management design. O150-01 remains an owner decision, and its recommended HMAC approach is not yet implementation-ready.

### G152-F02 — typed reconciliation evidence is not a trust boundary by itself

**Severity:** HIGH — unsafe retry risk.

G150 proposes replacing the coordinator's `evidence_verified: bool` with an immutable typed evidence object constructed by a verifier. In Python, a public dataclass or ordinary constructor can still be instantiated by arbitrary application code. Type annotations and frozen fields prevent some accidental mutation but do not prove that provider evidence was checked.

The current `external_operation.py` accepts a boolean in `reconcile_external_operation()`; `external_operation_coordinator.py` exposes `reconcile(..., evidence_verified: bool, ...)`. The proposed type is a useful data contract, but not sufficient proof of provenance.

**Required resolution before P0 freeze:**
1. Define one application-level reconciliation service as the only supported entry point for provider reconciliation.
2. Put provider history retrieval, pagination/completeness checks and exact identity/recipient/amount verification inside that service boundary.
3. Make the coordinator accept only a verified result from that boundary, or accept a verifier capability and invoke it itself.
4. Keep low-level state transition functions private to the application boundary where practical; do not treat a publicly constructible DTO as cryptographic proof.
5. Record the evidence reference hash and verification outcome, never raw provider payload or charge ID.

The exact enforcement mechanism remains a design choice. O150-04 is not closed by merely adding a dataclass.

### G152-F03 — CLAIMED expiry recovery is not represented by the current expiry function

**Severity:** HIGH — recovery and lease semantics.

G150/G151 distinguish:
- expired CLAIMED with durable proof that the provider call never started: safe release;
- expired RUNNING: UNKNOWN, because the provider effect may have happened.

The current `expire_external_operation_lease()` transitions both CLAIMED and RUNNING to UNKNOWN. The current coordinator's `expire_lease()` calls that function without a state-specific release path. The current state graph permits CLAIMED → RETRYABLE_FAILURE, but does not permit CLAIMED → PREPARED.

This is conservative, but it does not implement the proposed safe release of an expired CLAIMED operation.

**Required resolution before P0 freeze:**
1. Preserve the ordering invariant: persist CLAIMED, then persist RUNNING and commit, and only then invoke the provider.
2. Define whether a durable CLAIMED state with no RUNNING transition is sufficient proof that no provider call began. If any call path can invoke the provider before RUNNING commits, it is not sufficient.
3. Define an exact CAS transition for expired CLAIMED to the chosen safe state, with lease token, fencing version, expected status and audit in one transaction.
4. Keep expired RUNNING → UNKNOWN and prohibit automatic reclaim of UNKNOWN.
5. Define crash/failure behavior between CLAIMED, RUNNING commit and actual network invocation. A crash after RUNNING commit remains UNKNOWN even if the request may not actually have left the process.

No code change is authorized by this finding.

### G152-F04 — PAYMENT identity hash, fingerprint and amount semantics need separate version contracts

**Severity:** MEDIUM/HIGH — idempotency compatibility and refund correctness.

G150 separates the unique identity tuple from the fingerprint. G151 recommends a keyed HMAC for the external reference and a versioned SHA-256 fingerprint. The current `GenerationOperationFingerprint` in `generation_models.py` validates a 64-character lowercase SHA-256 digest, while the current envelope accepts a 64-character lowercase hex `external_reference_hash`. Those shapes can carry digests, but they do not themselves record algorithm version, key version or canonicalization version.

G151 also correctly leaves refund amount encoding blocked pending verified provider sign/representation. Therefore the fingerprint must not include a guessed normalized amount.

**Required resolution before P0 freeze:**
1. Define distinct version metadata for external-reference pseudonymization and request fingerprint canonicalization.
2. Define how stored records are interpreted after either version changes.
3. Keep the fingerprint allowlist strict and reject unknown fields.
4. Include refund amount only after authoritative amount representation and comparison semantics are verified; no `abs()`, guessed sign inversion or implicit normalization.
5. Ensure a fingerprint change for the same canonical identity causes a conflict, not a second operation.

This review does not assert Telegram refund amount sign or representation.

### G152-F05 — read-only readiness needs a read-only interface, not only a purpose label

**Severity:** MEDIUM — least privilege and readiness safety.

G150 defines `PAYMENT_OPERATION_READINESS` as read-only and says read-only UoW exposes no mutating methods. However, the current `ExternalOperationUnitOfWork` Protocol includes mutation methods such as insert, claim, transition, expire, reconcile and append audit. A runtime purpose check may reject writes, but the static interface still advertises them.

**Required resolution before P0 freeze:**
1. Define a separate read-only capability Protocol exposing only the exact schema/status reads required for readiness.
2. Ensure `PAYMENT_OPERATION_READINESS` cannot be opened with `write=True`; reject the invalid combination before SQL.
3. Do not return a mutable UoW view from the readiness capability.
4. Keep migration/DDL execution outside application startup and outside readiness.
5. Add acceptance evidence for a SQL-spy/read-only connection proving readiness issues no writes.

The G151 capability matrix is directionally correct; this interface-level gap must be resolved in the P0 contract.

### G152-F06 — workflow correlation and retention are coupled

**Severity:** MEDIUM — auditability and deletion lifecycle.

G150/G151 propose an optional persisted `workflow_id` linking separate cancellation and refund operations. G151 also correctly leaves audit retention and deletion subject to O-113 and G34 decisions.

A workflow identifier is not sensitive by itself, but the correlation it enables can persist a relationship between payment effects. Deleting one operation or audit record while retaining the other can leave partial correlation; retaining both indefinitely would contradict the stated no-indefinite-retention rule.

**Required resolution before schema approval:**
1. Specify whether workflow correlation is retained, anonymized or removed with the operation records.
2. Define how partial deletion/anonymization preserves referential integrity without retaining unnecessary personal data.
3. Do not create a retention period or legal basis in code.
4. Keep O-113 legal/retention decisions and G34 lifecycle/deletion decisions as independent gates.

O150-03 and O150-08 remain owner decisions; this finding does not approve `workflow_id` or retention.

### G152-F07 — cancellation chain identity remains conditional on provider semantics

**Severity:** MEDIUM — canonical identity stability.

G150/G151 recommend identifying auto-renew cancellation by a stable subscription-chain identity, preferably the initial charge identity rather than a mutable latest charge. G151 explicitly qualifies this with provider-contract confirmation.

The reviewed sources and G140 summary do not establish, by themselves, that the initial charge ID is a permanent, unique and immutable identifier for every auto-renew chain in all relevant Telegram Stars cases.

**Required resolution before identity contract freeze:**
1. Verify the exact Telegram Bot API subscription/recurring-payment identity fields and lifecycle semantics from authoritative documentation.
2. Confirm how the local `telegram_subscription_chains` ledger maps those provider identities and handles legacy/recovered chains.
3. If initial charge identity is not authoritative, define a stable local chain key with a proven one-to-one mapping and exact reconciliation path.
4. Do not substitute latest charge ID or a guessed concatenation.

Until verified, cancellation reference semantics remain conditional. No Telegram API call or live transaction inspection was performed.

## 4. Consolidated dependency order

The following order minimizes rework and avoids approving an incomplete P0 contract:

1. **O150-01 identity:** settle reference canonicalization, key-version lookup/rotation and stable deduplication.
2. **O150-02 fingerprint:** settle separate fingerprint versioning and immutable allowlist; keep refund amount excluded until verified.
3. **O150-03 workflow correlation:** decide whether persisted `workflow_id` is necessary and how it follows retention/deletion.
4. **O150-04 evidence:** define trusted verifier boundary, exact evidence provenance, complete history and outcome rules.
5. **O150-05 expiry:** define CLAIMED safe-release proof and exact CAS; retain RUNNING → UNKNOWN.
6. **O150-06 lease duration:** retain configurable policy with no production value until actual provider timeout bounds are verified.
7. **O150-07 transaction purposes:** define distinct read-only readiness capability and purpose/write compatibility.
8. **O150-08 audit:** approve minimal fields only conditionally; resolve G34 and O-113 retention/deletion dependencies separately.
9. Reconfirm cancellation chain identity against authoritative Telegram contract before coding that operation.
10. Produce the final P0 source delta list with exact method signatures and source SHA preconditions; obtain separate source approval.
11. Resolve schema/migration scope and approval separately.
12. Author and run tests only after their separate permissions; no Actions before 2027-01-01 absent separate approval.

## 5. Decision status and approval boundaries

- G148 Option A remains approved as architecture direction.
- O150-01 through O150-08 remain **not approved** unless the owner explicitly answers each.
- G152 does not convert «Продолжай» or this review permission into owner approval of those decisions.
- No source changes, schema/DDL/migrations, tests, compilation, Actions, DB operations, Telegram API calls, production changes, deployment, merge or PR workflow changes were made or authorized.
- G34 and O-113 remain separate blockers for lifecycle, retention and deletion design.
- Refund and cancellation processing remain **not certified production-ready**.

## 6. Recommended next step

After the owner resolves O150-01..08, prepare a final P0 contract freeze and exact source delta list. Until then, continue only source-independent review/documentation; do not implement around unresolved identity, evidence, recovery or retention semantics.

**Conclusion:** Option A is a valid approved architectural direction, but G152 identifies seven contract clarifications that should be closed before source approval. No implementation or runtime readiness is claimed.
