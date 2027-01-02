# WP533 — durable processed-canceled subscription reconciliation design

## 1. Problem statement

WP530/WP532 correctly recover T1 receipts while their inbox status is `received`. They do not recover the second-stage gap:

1. T2 applies a durable Telegram `canceled` update and commits inbox status `processed`, subscription auto-renew disabled, and chain auto-renew disabled.
2. The process exits before `reconcile_canceled_subscription_operation` commits its ExternalOperation transition.
3. The WP531 scanner selects only `received` receipts. The processed canceled receipt is now invisible to automatic recovery.

The existing reconciliation function is local-only and idempotent for ExternalOperation state, but it has no durable completion marker on the inbox receipt. Retrying it by scanning every processed canceled receipt forever would create an unbounded repeated scan and no explicit distinction between evaluated and pending reconciliation.

## 2. Source-grounded invariants

- T1 persists the Telegram update receipt and keyed payload digest; raw invoice payload is not stored.
- T2 is the only owner of the provider-state-to-local-subscription transition. It uses Authorization Fence first, payment lock second, and commits the receipt's processed status with the subscription/chain auto-renew mutation.
- The cancellation reconciliation path independently reacquires Fence then payment lock, verifies the exact processed canceled receipt, HMAC-matches its confirmed chain, checks ordering and local cancellation state, resolves exact HMAC identity aliases, and verifies the ExternalOperation fingerprint.
- The incoming canceled event proves the observed target state only. It does not prove that our cancellation API request caused that state. The operation must never be promoted to SUCCEEDED from this evidence alone.
- ExternalOperation reconciliation and inbox T2 currently run in separate transactions. A durable marker must be committed atomically with the reconciliation decision, not in a third transaction.
- SQLite is the only implemented subscription-update backend. PostgreSQL must continue to fail closed; this work must not imply parity.

## 3. Recommended contract

Add a separate inbox field, tentatively `cancellation_reconciliation_status`, with the closed set:

- `not_applicable`: receipt is not a processed canceled receipt awaiting reconciliation.
- `pending`: T2 committed a canceled receipt and its second-stage reconciliation is outstanding.
- `completed`: the local reconciliation evaluation completed. This does not mean Telegram cancellation causality was proven or that ExternalOperation succeeded.
- `needs_review`: automatic evaluation found an ambiguity or missing evidence; the receipt is parked for operator review and excluded from automatic retry.

No new independent lease, RUNNING state, attempt counter, or retry owner is introduced.

### State transitions

- T1 insert: `not_applicable` for all receipts.
- T2 processing a `canceled` receipt: atomically set inbox `status='processed'` and reconciliation status `pending` in the same fenced transaction.
- T2 processing `active` or `failed`: reconciliation status remains `not_applicable`.
- Reconciliation success in the local sense (the exact operation is already SUCCEEDED, or the exact ambiguous operation is moved to NEEDS_REVIEW because causality is unproven): atomically transition `pending -> completed` with the ExternalOperation/audit mutation in the same cancellation UoW.
- A deterministic evidence gap (missing key, chain mismatch, earlier pending receipt, local state mismatch, identity/fingerprint conflict, or an operation in a non-reconcilable terminal state): atomically transition `pending -> needs_review` and retain a bounded reason code. Never infer provider causality.
- A transient exception or process crash before commit: transaction rollback leaves `pending`; the worker retries later.
- Repeating a terminal `completed` or `needs_review` request is idempotent and creates no duplicate audit event.

A missing matching cancellation operation is not treated as proof of success. It is a deterministic evidence outcome that must be explicitly classified and retained; default recommendation is `needs_review` unless the product contract proves no internal cancellation operation was expected.

## 4. Durable scan and worker

Add a purpose-bound read-only scan method for `processed`, `state='canceled'`, `cancellation_reconciliation_status='pending'` receipts. Return only the existing minimal candidate DTO: user ID, bot identity, update ID, state, and receipt timestamp.

The scanner must:
- page with a deterministic composite key that cannot permanently starve later receipts for a user;
- use a dedicated matching index;
- return no payload, digest, key version, payment profile, or operation details;
- end its read-only UoW before reconciliation starts.

WP532's worker invokes the existing canonical reconciliation service for these candidates. It must not duplicate HMAC, chain, lock, fingerprint, or ExternalOperation transition rules. T2 recovery and processed-canceled reconciliation are distinct bounded passes, with separate counters and error isolation.

The reconciliation service owns the state marker update inside the same Fence-first/payment-second UoW as the ExternalOperation mutation. The worker does not write the marker.

## 5. Migration and compatibility

The recommended SQLite change is an additive, versioned migration after schema v5:

- add the reconciliation status column with a closed CHECK constraint;
- backfill already-processed canceled receipts to `pending` so the historical crash window is recoverable;
- set all other existing receipts to `not_applicable`;
- add an index covering user keyset and pending reconciliation lookup;
- extend read-only schema readiness to verify the exact column, constraint and index;
- update migration manifest key, predecessor/result versions and raw-byte SHA-256.

The migration must be authored and structurally tested only. It must not be applied to any live database as part of WP533 source work. Normal startup remains read-only. No PostgreSQL migration or adapter is included; Postgres stays fail-closed.

Before writing the migration, confirm exact existing SQLite v5 schema/readiness invariants and test fixture setup. Do not silently alter the existing v5 artifact or checksum.

## 6. Required tests

1. T2 canceled update commits `processed + pending` atomically; forced failure rolls both back.
2. T2 active/failed update leaves reconciliation state `not_applicable`.
3. Existing processed canceled rows are backfilled to `pending`; other rows remain `not_applicable`.
4. Read-only scan returns only pending processed-canceled receipts and exposes no sensitive fields.
5. Composite keyset pagination covers multiple receipts for one user and multiple users without starvation.
6. Reconciliation moves the exact ExternalOperation to NEEDS_REVIEW, not SUCCEEDED, and commits marker `completed` atomically.
7. Deterministic evidence gaps become `needs_review` and are excluded from subsequent automatic scans.
8. An exception before commit leaves marker `pending` and operation/audit unchanged.
9. Repeating reconciliation after completion is idempotent and adds no audit event.
10. Concurrent workers cannot create duplicate transitions/audit events; use independent DB connections and deterministic barriers, not sleeps.
11. Blocked Authorization Fence is respected in the same existing narrow way as current cancellation reconciliation.
12. PostgreSQL adapter remains explicitly fail-closed.

## 7. Open implementation checks

- The current v5 migration creates inbox status values but has no cancellation-reconciliation marker.
- Current WP531 scanner is keyed only by user ID and selects the oldest `received` receipt. It cannot safely be reused for a multi-row processed-canceled queue without a new composite cursor.
- The exact query/index plan must be checked against the SQLite index ordering before implementation.
- Existing cancellation reconciliation returns several deterministic evidence outcomes. The implementation must classify each outcome explicitly and ensure every terminal path persists a marker in the same UoW.
- The current ExternalOperation `NEEDS_REVIEW` transition is the intended safe terminal state where the target state is observed but causality is unverified.
- Retention/deletion policy for subscription inbox evidence remains a separate open decision. WP533 must not delete receipts or weaken evidence retention.

## 8. Boundaries

This document is a source-grounded implementation design, not an implementation. No source code, SQL migration, database, Telegram/provider API, Actions, production configuration, merge, or deployment is changed by this design artifact.
