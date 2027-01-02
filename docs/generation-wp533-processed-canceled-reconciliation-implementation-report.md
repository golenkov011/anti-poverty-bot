# WP533 — processed-canceled reconciliation implementation report

## Scope

This implementation closes the crash window identified in the WP533 design: T2 may commit a processed Telegram `canceled` receipt and disable local auto-renew, while the process exits before the matching `ExternalOperation` is reconciled.

The implementation remains source-only. It does not apply migrations or change a live database, Telegram configuration, provider configuration, production settings, merge state, or deployment.

## Implemented

- Added additive SQLite schema migration v6. The v5 migration artifact and its checksum remain unchanged.
- Added `cancellation_reconciliation_status` with the closed states `not_applicable`, `pending`, `completed`, and `needs_review`.
- Added a bounded reconciliation reason code column.
- Backfilled existing processed canceled receipts to `pending`; other receipts retain `not_applicable`.
- Added a partial index for processed canceled receipts whose reconciliation marker is pending.
- Extended read-only schema readiness to require the v6 columns, constraints, and partial index.
- T2 now commits `status='processed'` and `cancellation_reconciliation_status='pending'` together for canceled updates. Active and failed updates remain `not_applicable`.
- Added a read-only scan with the deterministic composite key `(received_at, user_id, bot_identity, update_id)`. The scan returns only the existing minimal recovery DTO.
- Reconciliation now commits its terminal marker in the same Fence-first/payment-second UoW as the ExternalOperation transition and audit event.
- Deterministic evidence gaps are parked as `needs_review`; transient exceptions roll back and leave `pending`.
- A Telegram canceled event still cannot promote an ExternalOperation to `SUCCEEDED`. When the exact operation is not already successful, the existing conservative transition to `NEEDS_REVIEW` is retained.
- Added a separate bounded worker pass for processed-canceled reconciliation. Failure in the T1/T2 pass does not suppress the second pass. The long-running worker carries the composite cursor between cycles so a repeatedly failing first page cannot monopolize every bounded pass; the cursor resets after the scan reaches the end.
- PostgreSQL remains explicitly fail-closed; no PostgreSQL adapter or migration was added.

## Regression coverage authored

- v6 manifest chain, checksum declaration, additive migration structure, and historical backfill behavior, including a focused SQLite migration test that checks processed-canceled rows are backfilled while active and unprocessed rows are not.
- Schema readiness for v6 columns, constraints, and index.
- Atomic T2 marker creation for canceled updates; active/failed states remain `not_applicable`.
- Composite-key pagination across multiple receipts for one user and multiple users.
- Deterministic evidence gaps are parked and excluded from subsequent scans.
- Failure to write the reconciliation marker rolls back the ExternalOperation and audit changes.
- Repeated reconciliation is idempotent.
- Two independent worker threads cannot create duplicate reconciliation audit events.
- Worker pass failure isolation.
- Existing PostgreSQL scan fail-closed contract remains in place.

## Verification status and boundaries

The source and test changes are committed on the integration branch. The v6 migration SQL was additionally exercised against an isolated in-memory SQLite database: it applied successfully, backfilled only processed canceled receipts to `pending`, left active and unprocessed receipts at `not_applicable`, and created the partial index. The manifest SHA-256 for the exact v6 artifact was independently recalculated and matched. The repository test suite has **not** been executed in this session: a local repository checkout is unavailable, and GitHub Actions was not launched. Therefore this report does not claim that tests or a build pass.

The migration artifact is committed but has not been applied to any database. No GitHub Actions workflow, production database, Telegram API, payment provider, Neon, Infrlo, merge, or deployment was intentionally invoked.
