# G141 — Refund External-Operation Lease and Cancellation Saga Design Packet

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review type:** source-contract comparison and design specification  
**Status:** design only; no implementation authorization and no source/test/schema changes.

## 1. Purpose

Define the next safe design step for G139-F01 (concurrent refund handlers) and G139-F02 (Telegram auto-renew cancellation preceding durable refund reservation), while reusing the existing ExternalOperation domain model where possible.

## 2. Existing reusable contracts found

Inspected:
- `external_operation.py` — blob SHA `18ab2b92b7b81efc3832c8810d95fb812cead97a`
- `external_operation_repository.py` — blob SHA `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0`
- `external_operation_coordinator.py` — blob SHA `6cfc0eb0027c28ee43996a2698cce61a9c0679f0`

Existing pure domain already provides:
- PAYMENT domain scoped by user_id and deliberately not by product generation;
- PREPARED, CLAIMED, RUNNING, SUCCEEDED, RETRYABLE_FAILURE, UNKNOWN, NEEDS_REVIEW and CANCELLED states;
- lease owner, lease token, expiry, attempt count and fencing version;
- claim/transition CAS contract using expected status + fencing version + exact lease token;
- expired in-flight lease becomes UNKNOWN, never automatically retryable;
- UNKNOWN/NEEDS_REVIEW require explicit verified evidence before reconciliation;
- repository UoW contract for one transaction containing operation state and append-only audit;
- bounded unresolved-operation reads.

Important limitation: the inspected `ExternalOperationRepository` is a Protocol. The current branch's existence of the pure model, protocol and coordinator does not prove a concrete production SQLite/PostgreSQL adapter, migrated schema, readiness gate, or runtime wiring. Do not treat this as an immediately usable persistent refund journal.

## 3. Design decision candidate — one lease per external side effect

A refund workflow can contain two distinct Telegram side effects:
1. cancel auto-renewal for the exact original subscription charge (only if required);
2. refund the exact paid charge.

They must not be represented as one ambiguous API call. Each external effect needs its own durable operation identity and outcome.

Candidate operation types:
- `telegram_stars_cancel_auto_renew`
- `telegram_stars_refund_payment`

Both use PAYMENT domain, exact user scope, provider `telegram`, no product generation context, and a non-secret fingerprint/reference hash. Do not put Telegram IDs, bot tokens, raw payloads, or financial details into generic audit metadata. The existing envelope currently exposes only an external_reference_hash, so the exact correlation strategy must be designed without extending the public envelope casually.

## 4. Refund operation lifecycle

Candidate state flow:
1. Prepare refund operation and audit receipt in one transaction.
2. Claim with unique owner, lease token and fencing version.
3. Persist RUNNING before making the Telegram request; do not hold a DB transaction open during network I/O.
4. On explicit Telegram success, transition to SUCCEEDED under the exact lease.
5. On explicit rejection that proves no refund occurred, transition to RETRYABLE_FAILURE only if the API result is definitive and policy permits retry.
6. On timeout, disconnect, process crash, or ambiguous response, transition to UNKNOWN (or let lease expiry move it to UNKNOWN).
7. Reconcile UNKNOWN only from verified Telegram transaction history for the exact original charge and recipient; do not retry while outcome is unknown.
8. Finalize local payment/subscription/inbox state in a separate atomic transaction, guarded by exact payment state and user lock.

The lease prevents two live handlers from intentionally owning the same operation. It cannot guarantee Telegram idempotency by itself; UNKNOWN handling and evidence-based reconciliation remain mandatory.

## 5. Composite workflow / saga boundaries

The optional auto-renew cancellation and refund are not one atomic transaction with Telegram. Candidate orchestration:

- If auto-renew cancellation is required, create and execute its own operation first.
- If cancellation is confirmed, persist the exact local subscription/chain sync and cancellation operation receipt.
- Only then prepare/claim the refund operation and persist `refund_pending` before calling Telegram refund.
- If the refund reservation fails after cancellation, retain the confirmed cancellation result and show a distinct partial state: auto-renew disabled, refund not yet initiated. Do not automatically re-enable auto-renew.
- If the refund result is unknown, leave refund operation UNKNOWN and reconcile history; never infer success from a timeout.
- If refund succeeds but local finalization fails, keep the operation receipt and retry only the local idempotent finalization, not the Telegram refund request.

This preserves the current useful ordering rule that no refund request is sent before a durable local reservation, while making the prior cancellation an explicit, recoverable completed stage.

## 6. Required persistence and readiness questions

Before implementation, owner approval is required for:
- whether to add the ExternalOperation schema now or retain a narrowly scoped refund-operation table until the general adapter is ready;
- the exact operation identity and uniqueness key for one refund per Telegram charge;
- lease duration, stale-lease recovery policy, and whether an operator may reclaim a lease;
- the exact definition of a definitive Telegram rejection versus an unknown outcome;
- how to correlate cancellation and refund operations without storing raw charge IDs in audit metadata;
- what user-facing partial states are exposed;
- minimal audit fields and retention/deletion interaction;
- whether the operation repository adapter is implemented and ready for both SQLite and PostgreSQL.

No retention period is proposed. G34, D-01–D-10 and owner retention decisions remain separate approval gates.

## 7. Acceptance matrix to prepare before implementation

- Two simultaneous refund handlers: exactly one obtains the live lease.
- Stale worker with old fencing version cannot finish or overwrite a newer claim.
- Crash before Telegram call: lease expiry leads to UNKNOWN conservatively unless evidence proves no call was made.
- Crash after Telegram success but before local completion: reconciliation finds the exact refund and finalizes locally without a second API call.
- Telegram timeout: no blind retry.
- Definitive API rejection: only the approved retry path may return to retryable state.
- Cancellation succeeds, refund reservation fails: cancellation remains recorded; no refund call occurs; operator can resume safely.
- Refund succeeds, local payment finalization fails: local finalization is recoverable without another Telegram refund.
- Refund of an older charge does not cancel a later entitlement.
- SQLite/PostgreSQL state, lease, fencing, audit, and rollback parity.
- No raw secrets or unnecessary financial/Telegram identifiers in logs or audit records.

## 8. Authorization boundary

This packet does not authorize:
- implementation in `commercial_storage.py`, `commercial.py`, or any other source file;
- new DDL, migrations, database access, or Neon changes;
- tests, compile, GitHub Actions, or CI;
- Telegram API calls or live payment operations;
- production, Infrlo, deployment, merge, or PR workflow changes.

A separate, exact owner approval is required before source or schema changes. Test execution remains a separate approval gate.

## 9. Current release evidence

The existing refund path has useful safeguards, but G139-F01/F02 remain design-level risks. The pure ExternalOperation model is not proof of persistent runtime integration. Refund concurrency, process-crash recovery, and SQLite/PostgreSQL parity remain unverified.
