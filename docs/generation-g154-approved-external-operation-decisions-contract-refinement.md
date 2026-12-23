# G154 — Approved ExternalOperation Decisions: Contract Refinement

**Date:** 2026-12-23  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Depends on:** G148–G153, G106, G140, G147  
**Status:** documentation-only contract refinement; owner decisions O150-01..08 approved; no source/schema/test authorization

## 1. Purpose

G153 records explicit owner approval of all O150-01..08 without amendment. G154 converts those approved principles and the seven G152 findings into implementation-neutral contract rules.

This document does not modify source code, schema, database, migrations, tests, CI, Telegram, production, deployment, merge or PR workflow. It does not choose retention periods, create secret material, or approve any operational execution.

## 2. Source and provider evidence reviewed

Exact branch source baseline was re-read for:
- `external_operation.py` — `18ab2b92b7b81efc3832c8810d95fb812cead97a`
- `external_operation_repository.py` — `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0`
- `external_operation_coordinator.py` — `6cfc0eb0027c28ee43996a2698cce61a9c0679f0`
- G151 — `62a01bf3b301fe3f9afe1757a3527038bbf16f07`
- G152 — `686824d04b08bce39349270748e94729239f38bd`

Official Telegram references checked on 2026-12-23:
- Bot API: https://core.telegram.org/bots/api
- Telegram Stars bot payments: https://core.telegram.org/bots/payments-stars
- Telegram API bot subscriptions: https://core.telegram.org/api/subscriptions
- `messageActionPaymentSentMe`: https://core.telegram.org/constructor/messageActionPaymentSentMe

Relevant documented facts:
1. Bot API `SuccessfulPayment` exposes `is_recurring`, `is_first_recurring`, `subscription_expiration_date` and `telegram_payment_charge_id`.
2. Bot API `editUserStarSubscription` accepts `telegram_payment_charge_id` as the payment identifier for the subscription.
3. Telegram's bot-subscription API documentation specifies cancellation using the `charge_id` from the service message for the **first subscription payment**.
4. Telegram documents that a bot may have multiple active subscriptions for the same user. Therefore a user-level key is insufficient; every chain must be isolated.
5. The Bot API refund method takes the exact `telegram_payment_charge_id` of the payment being refunded. Successful payment amount is an integer in the smallest currency unit; the exact refund-history comparison semantics still require a separately verified implementation contract.

These sources support using the first subscription charge as the cancellation reference for the Bot API flow, provided the local chain ledger preserves that exact first-charge association. They do not justify substituting the latest renewal charge.

## 3. Refined contract decisions

### 3.1 O150-01 — stable identity across HMAC key rotation

Approved identity tuple remains:
`(domain, user_id, provider, operation_type, external_reference_hash)`.

To prevent key rotation from creating a second operation for the same provider effect, the implementation contract shall use a versioned identity-alias registry:

- Each reference digest is computed as HMAC-SHA-256 over typed canonical bytes containing algorithm version, provider, reference kind and exact provider reference.
- Each digest alias is stored with its non-secret key-version identifier. Raw provider reference and HMAC key are never persisted in the generic operation/audit record.
- A logical operation can have more than one digest alias during a controlled key rotation; all aliases resolve to the same immutable `operation_id`.
- Lookup must query every key version still valid for the approved operation-retention period before preparing a new operation.
- Unique constraints must prevent one alias from being attached to two operations and prevent concurrent prepare under old/new key versions from creating duplicate operations.
- Rotation procedure: deploy dual-read support; add new aliases for existing retained operations using the authorized key-management process; verify complete alias coverage; only then make the new key the primary write key. Keep old-key lookup until the approved retention window ends.
- If historical alias coverage cannot be proven complete, stop new external effects for the affected identity and require reconciliation; never fall back to a new operation UUID.

This is a contract requirement, not a decision to implement a particular secrets manager. Key storage, access control, backup and rotation execution require a separate security review. No key or secret value is included in this repository document.

### 3.2 O150-02 — separate version domains

Persist distinct non-secret version metadata for:
- external-reference canonicalization/HMAC algorithm and key version;
- operation fingerprint canonicalization/schema version;
- operation envelope/schema version.

The fingerprint remains SHA-256 over a strict immutable allowlist. It must include its canonicalization version in the canonical bytes. The external-reference digest version is not inferred from the fingerprint version.

A same-identity fingerprint mismatch is a hard conflict. It never creates a second provider operation.

Refund amount must not enter the fingerprint until the provider history representation, sign and exact matching semantics are confirmed. No absolute-value conversion, guessed sign inversion, float conversion or silent normalization is allowed.

### 3.3 O150-03 — workflow correlation lifecycle

Persist optional opaque `workflow_id` on each generic operation record. It is not a uniqueness key, provider reference, authorization credential or substitute for operation identity.

Cancellation and refund remain separate operations:
- cancellation identity references the stable initial charge for the exact subscription chain;
- refund identity references the exact original charge being refunded;
- both may share a workflow UUID.

The workflow identifier follows the same retention/deletion lifecycle as the linked operation records. No separate indefinite workflow history is allowed. A future approved deletion/anonymization procedure must process linked records consistently and preserve only the minimum non-identifying integrity evidence required by the approved policy. No retention duration is set here.

### 3.4 O150-04 — trusted reconciliation boundary

A typed evidence object is data, not proof by itself. The application architecture shall provide one trusted reconciliation service as the supported entry point.

The service must:
1. Retrieve authoritative provider history outside any database transaction.
2. Follow every page/cursor needed for the exact query window and record whether pagination is complete.
3. Verify provider, operation identity, exact original charge/chain reference, recipient/user and amount where the provider contract exposes them.
4. Distinguish exact effect confirmed, complete evidence of effect absent, and inconclusive evidence.
5. Produce a minimal verified result with evidence hash, query coverage/completeness, observation time, identity digest and outcome.
6. Call the transaction-bound coordinator only with that verified result.

Handlers and arbitrary application services must not call a low-level `reconcile(..., evidence_verified=True)` path. The coordinator must not treat a publicly constructible dataclass or a boolean as proof. Internal module boundaries and dependency wiring must make the verifier the only supported source of verified evidence.

State outcomes:
- exact effect confirmed → local finalization only; no provider retry;
- complete authoritative proof of no effect → RETRYABLE_FAILURE; a new claim/fence is required;
- incomplete pages, missing fields, mismatch, malformed response or provider outage → UNKNOWN/NEEDS_REVIEW; no retry.

### 3.5 O150-05 — CLAIMED vs RUNNING recovery

The provider invocation ordering is a hard invariant:

1. Persist CLAIMED with lease and audit; commit.
2. Persist RUNNING with exact owner/token/fence and audit; commit.
3. Only after the RUNNING transaction exits successfully may the worker invoke the provider.
4. Provider call occurs outside all database transactions.

Under this invariant:
- expired CLAIMED can transition to RETRYABLE_FAILURE only if the repository proves the exact row is still CLAIMED with the same lease token/fencing version, and no RUNNING transition exists;
- expired RUNNING transitions to UNKNOWN;
- UNKNOWN is never automatically claimed;
- any code path that calls the provider before RUNNING is durably committed invalidates the safe-release rule and must fail acceptance review.

The CLAIMED release operation must be an exact status + token + fencing CAS with audit in the same transaction. No generic expiry routine may silently treat CLAIMED and RUNNING identically if the contract requires safe release of a never-started claim.

A crash after RUNNING commit but before the network call remains UNKNOWN. This is intentionally conservative.

### 3.6 O150-06 — configurable lease policy

Lease duration is injected per provider/operation type. It must be greater than the verified provider request timeout plus a bounded safety margin, with a configured upper bound. No production value is selected by G154.

Every lease mutation checks owner, token, expiry, status and fencing version. Stale workers cannot renew or finalize. Lease expiry is never external-effect evidence.

### 3.7 O150-07 — read-only readiness and transaction capabilities

Define separate capability interfaces:
- mutable Payment + ExternalOperation views for the four approved payment purposes;
- a read-only readiness view exposing only schema/version/status reads required by the readiness check.

The readiness interface contains no insert, claim, transition, expire, reconcile, audit append or notification methods. A readiness purpose with `write=True` is rejected before SQL. The readiness connection/transaction must be read-only where supported, and SQL-spy acceptance must prove no writes.

All composed payment mutations use one TransactionManager-owned connection and one transaction. No nested UoW, implicit commits or network calls inside the transaction. Migrations remain separate from application startup and readiness.

### 3.8 O150-08 — audit and retention

Audit contains only minimal transition facts, non-secret hashes, status transitions, actor/evidence references, UTC-aware time and schema version. It is immutable during the approved retention window, not indefinitely.

G34 lifecycle/deletion decisions and O-113 legal/retention decisions remain independent blockers. G154 creates no legal basis, retention duration, deletion trigger or exception.

## 4. Telegram chain identity conclusion

The official Telegram Bot API describes `editUserStarSubscription` using the payment charge ID for the subscription. Telegram's bot-subscription documentation is more explicit: bot cancellation uses the charge ID from the service message for the **first subscription payment**. Telegram also allows multiple concurrent subscriptions for one user.

Therefore the candidate stable reference for a bot subscription cancellation is the first recurring charge ID for that exact chain, not the latest renewal charge and not user_id alone.

Implementation preconditions:
- the local `telegram_subscription_chains` row must preserve the exact first charge ID;
- recovery/backfill must not guess the first charge from the latest payment or timestamp;
- one user may have multiple chains, each with a distinct first-charge identity;
- cancellation must be matched to the exact user and chain before calling Telegram;
- if the first-charge association is missing or ambiguous, the operation remains NEEDS_REVIEW; do not infer it.

This closes the provider-contract question at the documentation level. It does not prove that every existing local row is correctly populated. The local data mapping still needs a source-level audit and isolated test coverage before integration.

## 5. Updated P0 implementation prerequisites

Before source approval, a separate exact source delta packet must map:
1. identity alias model and lookup/prepare repository methods;
2. digest and fingerprint version fields;
3. trusted reconciliation service and removal of boolean-only trust;
4. CLAIMED release CAS distinct from RUNNING expiry;
5. read-only readiness Protocol and purpose/write validation;
6. workflow_id propagation and retention/deletion hooks (without inventing policy);
7. initial-charge chain mapping and safe handling of missing/ambiguous mappings;
8. one composed transaction boundary for Payment + ExternalOperation;
9. SQLite/PostgreSQL parity and concurrency acceptance cases.

The exact file/method changes, current source SHA preconditions and migration boundary must be enumerated before requesting source approval. No source file is approved for modification by G154.

## 6. Acceptance cases to carry into the implementation plan

- old/new HMAC aliases resolve to one operation during rotation;
- concurrent prepare using different still-valid key versions cannot create duplicate operations;
- same identity and fingerprint returns the same operation;
- same identity and changed fingerprint conflicts;
- digest/fingerprint versions are independently persisted and interpreted;
- incomplete provider pagination never authorizes retry;
- evidence object created outside the trusted verifier boundary is rejected by the application path;
- expired CLAIMED safely releases only if no RUNNING transition exists;
- expired RUNNING becomes UNKNOWN;
- crash after RUNNING commit never auto-retries;
- stale owner cannot finalize after fencing changes;
- readiness exposes no mutators and performs no writes;
- cancellation uses exact first-charge chain identity and handles multiple chains per user;
- missing/ambiguous initial-charge mapping blocks provider call;
- linked workflow operations follow the same approved deletion/retention outcome;
- SQLite and PostgreSQL have identical observable state-machine behavior.

No test is claimed authored or run.

## 7. Approval and execution boundaries

G153 owner approval remains in force. G154 refines the approved decisions but does not expand authorization.

Not performed or authorized:
- source-code changes;
- DDL/schema/migrations;
- tests, compilation or Actions;
- database access or modification;
- Telegram calls or live payment/refund/cancellation;
- production, deployment, merge or PR workflow changes.

G34, O-113, source-change approval, schema/migration approval, test authoring/execution approval and release approval remain separate.

**Conclusion:** G152's seven findings now have explicit contract-level resolutions or bounded prerequisites. Telegram's official bot-subscription documentation supports the first recurring charge as the stable cancellation reference, subject to verifying the local chain mapping. P0 source implementation is not yet authorized or certified.
