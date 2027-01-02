# G148 — Refund Operation Persistence and Recovery Decision Packet

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Type:** documentation-only architecture and owner-decision packet  
**Status:** proposed; no implementation authorization is implied.

## 1. Purpose and evidence baseline

G148 converts the open refund findings into an implementation decision:
- G147-F01: two refund handlers can both reach Telegram because `refund_pending` is not an exclusive external-operation claim.
- G147-F02: Telegram auto-renew cancellation and local synchronization can finish before the refund reservation; the partial workflow has no durable parent record.
- G147-F03: refund-history matching does not compare the returned Stars amount; sign/representation must first be verified against authoritative provider behavior.
- G139-F04: completed chain-cancellation confirmation evidence is deleted; retention and audit requirements remain an owner/legal decision.

Current source baseline:
- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `commercial_storage.py`: `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a`
- `external_operation_repository.py`: `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0`
- `external_operation_coordinator.py`: `6cfc0eb0027c28ee43996a2698cce61a9c0679f0`

The ExternalOperation model, repository Protocol and coordinator exist as pure contracts. A concrete SQLite/PostgreSQL adapter, migrated schema, readiness integration and refund runtime wiring have not been established by the reviewed evidence. This packet does not treat the Protocol as an operational persistence layer.

## 2. Required invariants

1. At most one live worker owns a refund attempt for one exact original Telegram charge.
2. The operation identity is stable across retries and independent of process/handler identity.
3. No database transaction remains open during Telegram network I/O.
4. Every state mutation is fenced by expected state, lease token and monotonically increasing fencing version.
5. A stale worker cannot complete or overwrite a newer claim.
6. Timeout, disconnect, process crash or ambiguous provider response never becomes an automatic retry permission.
7. A stale in-flight lease becomes `UNKNOWN`, not `RETRYABLE_FAILURE`.
8. `UNKNOWN` can be resolved only by verified provider evidence; until then no second refund call is made.
9. Telegram auto-renew cancellation and refund are distinct external effects with separate durable identities and outcomes.
10. A confirmed auto-renew cancellation is never automatically reversed because a later refund step failed.
11. Provider refund confirmation must match exact original charge and recipient; amount matching is fail-closed after the amount representation is verified.
12. Local entitlement/payment finalization is idempotent and can be retried without repeating the Telegram refund request.

## 3. Persistence architecture alternatives

### Option A — implement the existing generic ExternalOperation persistence contract

Implement a concrete repository/UoW adapter for SQLite and PostgreSQL, schema/migration, readiness checks and audit append in one transaction. Refund and auto-renew cancellation use PAYMENT-domain operations.

**Advantages**
- One lease/CAS/audit model reusable for other external effects.
- Existing pure model/coordinator can be reused rather than creating a parallel state machine.
- Clear long-term path for AI provider calls, reminders and other recoverable side effects where separately approved.

**Costs and risks**
- Larger foundational change than a refund-only patch.
- Requires proving one-transaction behavior, lock ordering, backend parity, migration/recovery and readiness before refund handlers depend on it.
- Existing interfaces may need additive changes for operation uniqueness/idempotency and provider-specific correlation; do not smuggle raw charge IDs or payment details into generic audit metadata.
- Cannot be called “ready” until concrete adapters and integration evidence exist.

### Option B — add a dedicated payment external-operation journal

Add payment-specific durable records for cancellation and refund, with uniqueness, lease/CAS, fencing, state transitions and minimal audit fields.

**Advantages**
- Narrower path to the payment vertical slice.
- Can be designed around exact Telegram charge identity and existing payment lock.
- Avoids pretending a generic Protocol is already backed by storage.

**Costs and risks**
- Duplicates concepts already modeled in ExternalOperation.
- Creates a second operation journal that later needs migration or consolidation.
- Still requires a schema migration, SQLite/PostgreSQL parity, readiness, retention and deletion policy.
- A quick table without full fencing and recovery semantics would only move the race, not close it.

### Recommendation

Do not patch the current `refund_pending` flag as if it were a lease, and do not call the existing generic Protocol as if it were persistent.

Preferred target is **Option A**, provided its implementation is treated as a complete foundational work package: concrete SQLite and PostgreSQL adapters, schema/migration, readiness, exact uniqueness, transactional audit, and integration tests. This best avoids a second competing journal and supports future recoverable external effects.

If the owner chooses a smaller payment-only implementation to protect the payment critical path, Option B is acceptable only as an explicitly temporary, fully specified journal with a separately approved consolidation plan. It must not be a partial lock-only patch. No implementation should begin until the owner selects A or B and separately approves the exact source/schema scope.

## 4. Operation identities and uniqueness

Two distinct operation kinds are required:
- `telegram_stars_cancel_auto_renew`
- `telegram_stars_refund_payment`

Candidate stable business idempotency key:
- refund: exact original Telegram `charge_id` + operation kind;
- cancellation: exact subscription-chain identity (the initial charge identity) + operation kind.

The persistence layer should enforce uniqueness on the canonical identity, not rely on a process-local UUID alone. Operation UUID remains the internal record identifier. User scope must match the existing payment owner. The raw Telegram charge identifier may be stored only in the narrowly authorized payment correlation field needed for exact reconciliation; generic audit metadata should contain only a non-reversible reference hash. Do not store bot tokens, raw invoice payloads, or financial answer data in operation audit.

Before schema approval, define how an existing operation is returned on duplicate prepare, how a terminal operation behaves, and how a new legitimate refund attempt is distinguished from a replay. One original charge must not create two independently executable refund operations.

## 5. Refund lifecycle

Proposed durable state flow:

1. **Prepare:** in one transaction create/find the unique refund operation and append its audit event.
2. **Claim:** atomically claim only an eligible state using expected status and fencing version; assign owner, random lease token and expiry.
3. **Mark running:** persist `RUNNING` before leaving the transaction.
4. **Provider call:** call Telegram outside the database transaction.
5. **Explicit success:** transition to `SUCCEEDED` only with the exact current lease/fence.
6. **Definitive rejection:** transition to a retryable state only when the exact Telegram response proves no refund occurred and retry policy explicitly allows it.
7. **Ambiguous outcome:** persist `UNKNOWN`; do not call refund again.
8. **Lease expiry:** an expired `RUNNING` operation becomes `UNKNOWN`, never directly retryable.
9. **Reconcile:** inspect authoritative Telegram transaction history for the exact original charge and expected recipient. If confirmed, complete the operation and run local finalization idempotently. If not found but the provider history is incomplete or ambiguous, retain `UNKNOWN`. Absence from a partial history page is not proof of failure.
10. **Local finalization:** in one transaction update payment/refund status and related subscription/chain/review/event state using exact identity and row-count checks. A local failure after provider success must lead to local finalization retry, not another Telegram refund.

The existing `payments.status='refund_pending'` can remain a user-facing/payment-domain projection, but it is not the lease and cannot authorize a second provider call by itself.

## 6. Auto-renew cancellation saga

Cancellation and refund must have separate operation records:

1. Prepare and claim the exact auto-renew cancellation operation.
2. Persist `RUNNING`, then call Telegram outside the transaction.
3. Record explicit success or `UNKNOWN`; do not assume cancellation from a timeout.
4. Synchronize the exact local subscription/chain state and persist the cancellation receipt atomically with the operation outcome.
5. Only after confirmed cancellation/local sync, prepare and claim the refund operation.
6. Persist the refund reservation before the refund API call.
7. If cancellation succeeds but refund preparation/reservation fails, expose a recoverable partial state: **auto-renew disabled; refund not yet initiated**. Do not reverse cancellation automatically.
8. If cancellation outcome is unknown, stop before refund and reconcile cancellation first.

The saga needs a durable correlation between its two operations, without combining them into one operation or one fictitious atomic Telegram transaction. The parent/workflow correlation field and user-visible operator states require explicit design approval.

## 7. Refund evidence and amount contract

Current code matches refund history by original transaction ID and outgoing receiver identity but omits amount comparison. G140 confirmed that Telegram's StarTransaction exposes an amount and receiver, while there is no separate currency field or refund boolean.

Before implementing amount comparison:
- verify authoritative Telegram documentation and/or controlled non-production evidence for the sign and representation of a refund transaction amount;
- define exact equality semantics against the original stored Stars amount;
- require amount to be present and exact;
- reject mismatched or missing amount as unconfirmed;
- preserve paginated history completeness and receiver checks.

Do not use `abs(amount)`, sign inversion, or any other guessed normalization. If the contract cannot be established, leave the refund unconfirmed and require operator review; do not weaken the existing evidence checks.

## 8. Required acceptance matrix

### Lease, fencing and concurrency
- Two simultaneous handlers for the same charge: exactly one live claim succeeds.
- Duplicate prepare returns the same canonical operation, not a second executable refund.
- A stale owner cannot mark running, succeed, retry or reconcile after fencing changes.
- Lease expiry during provider call yields UNKNOWN.
- A worker crash before/after request is recovered conservatively.
- Database contention and transaction rollback do not leave a claim without its audit receipt.

### Provider outcomes
- Explicit success produces one operation success and one local finalization.
- Definitive rejection follows only the approved retry policy.
- Timeout, disconnect, 5xx/unknown exception and process termination do not trigger a blind second refund.
- History pagination incomplete or unavailable leaves outcome UNKNOWN.
- Exact transaction/recipient/amount match confirms; missing or mismatched evidence does not.

### Saga and local recovery
- Cancellation succeeds, refund prepare fails: durable partial state, no automatic re-enable.
- Cancellation outcome UNKNOWN: refund is not attempted.
- Refund succeeds, local DB finalization fails: next run retries local finalization only.
- Old-charge refund does not cancel or shorten a later active entitlement.
- Repeated reconciliation and finalization are idempotent.

### Backend and release
- SQLite and PostgreSQL parity for unique identity, locks, CAS/fencing, rollback and transaction boundaries.
- Migration preflight, interrupted migration recovery and readiness failure behavior.
- No network I/O inside a database transaction.
- No secrets or unnecessary personal/financial content in audit.
- Retention/deletion behavior is covered by approved policy before production use.

Tests above are acceptance requirements only; none are claimed as authored or passed by this document.

## 9. Owner decisions and approval gates

The following decisions remain open:

- **O148-01:** choose Option A (generic ExternalOperation persistence) or Option B (temporary dedicated payment journal).
- **O148-02:** approve canonical uniqueness identity for refund and cancellation operations.
- **O148-03:** approve lease duration, expiry transition and operator recovery/reclaim policy.
- **O148-04:** approve definitive rejection vs UNKNOWN classification.
- **O148-05:** approve saga correlation and partial-state semantics.
- **O148-06:** approve refund amount evidence contract only after sign/representation is verified.
- **O148-07:** approve minimal audit fields and retention/deletion interaction; no retention duration is assumed.
- **O148-08:** approve exact source files, schema/migration scope and readiness integration.
- **O148-09:** approve test authoring separately from test execution.
- **O148-10:** approve non-production provider integration separately; production/Telegram actions and deployment remain separate gates.

This document itself authorizes no source changes, tests, compilation, Actions, schema/DB operations, Telegram API calls, production changes, deployment, merge or PR workflow changes.

## 10. Immediate next safe sequence

1. Owner selects Option A or B and answers the identity/lease/saga decisions.
2. Prepare an exact file-by-file implementation plan and migration contract.
3. Obtain separate source and schema approval.
4. Author tests under a separate test-authoring approval.
5. Obtain explicit test-run approval; execute SQLite first, then PostgreSQL test-branch parity.
6. Complete static and runtime evidence review before any provider or production release gate.

**Current conclusion:** refund processing is not certified production-ready. The known concurrency and saga gaps remain open until an approved durable operation journal is implemented and verified.
