# WP532 — subscription-update recovery worker orchestration

## Scope

WP532 adds a bounded background worker around the WP531 read-only scan. Every candidate is passed to the existing apply_subscription_update T2 service; the worker does not reproduce HMAC, sequence, consent, Authorization Fence, or payment-lock rules and does not call Telegram.

## Execution contract

- One cycle processes at most 100 candidates by default, with pages of at most 25 (both bounded and validated).
- Pagination uses the WP531 ascending user-ID keyset.
- The scanner yields at most the oldest pending receipt per user. Therefore a failed receipt does not expose a later receipt for that same user during the current pass; other users continue.
- T2 exceptions are isolated per candidate. The receipt remains governed by T2 and is eligible for a later cycle; the worker does not mutate it to needs_review.
- A T2 result of needs_review is not retried as an automatic success.
- For a canceled candidate, reconciliation runs only after T2 returns processed or already_processed. Reconciliation exceptions are isolated and surfaced in safe logs.
- Logs include exception types or bounded outcome labels only; they do not include invoice payloads, HMAC material, or user identifiers.
- The worker sleeps between cycles and is cancellable by process supervision.

## Process supervision

main.run_workers now supervises polling, reminders, and subscription-update recovery as one process unit. An unexpected normal or exceptional worker termination is surfaced and cancels polling plus the other worker. Normal polling shutdown cancels all workers.

## Backend and safety boundaries

The service remains SQLite-only and fails closed on PostgreSQL. No lease, retry counter, schema migration, or second state machine is added. T2 remains the only state-transition owner. The processed-canceled reconciliation crash window documented in WP530 section 4 remains open for WP533.

## Tests added

- Failure isolation across users.
- User-keyset pagination and cycle budget.
- Canceled-event reconciliation only after successful/already-processed T2.
- Reconciliation failure isolation.
- Process supervisor surfaces recovery-worker failure and cancels polling.
- Normal polling shutdown cancels all workers.

## Verification

Tests were authored but not executed: this runtime has no local repository checkout and GitHub Actions has not been run. No claim is made that the branch builds or tests pass.

No Actions workflow, production configuration, live database, Telegram/provider API, migration, merge, or deployment was invoked.
