# WP530 — durable subscription-update recovery worker design

## 1. Problem and goal

T1 persists a Telegram subscription update in `telegram_subscription_update_inbox` with status `received`. T2 applies it in a separate fenced transaction. If T2 raises after T1 commits, the receipt remains durable and unapplied. The live handler catches the exception and returns normally. There is currently no global pending-receipt scanner or supervised retry worker.

Goal: make every durable T1 receipt eventually reach the existing T2 decision path after transient failures and process restarts, without changing payment entitlement semantics or bypassing Authorization Fence.

## 2. Source facts

- `commercial.py::subscription_updated` performs T1, then T2, then (for processed canceled updates) cancellation-operation reconciliation.
- `record_subscription_update` stores only a keyed payload digest and key-version metadata; raw invoice payload is not persisted.
- `apply_subscription_update` opens `SUBSCRIPTION_UPDATE_APPLY`, acquires Authorization Fence first, payment scope second, and revalidates the receipt, HMAC, exact subscription chain, sequence ordering and consent before mutation.
- T2 is atomic. Existing test `test_t2_failure_keeps_t1_receipt_and_retry_applies_once` injects a database trigger failure and proves the T1 receipt remains `received`, subscription/chain state is unchanged, and a later explicit retry applies exactly once.
- `SQLiteTransactionSession.begin(read_only=False)` starts `BEGIN IMMEDIATE`. Thus current SQLite write UoWs serialize competing writers before the domain Fence checks.
- Current subscription-update service and capability are SQLite-only and explicitly refuse non-SQLite backends.
- Current application capability `list_pending_updates(user_id=...)` requires the caller to have already acquired that user's Fence and payment locks. It cannot safely serve as a global scheduler scan.
- Current startup supervises Telegram polling and the reminder worker; it does not start a subscription-update recovery worker.

## 3. Recommended architecture

### 3.1 Separate read-only candidate scan

Add a purpose-bound `SUBSCRIPTION_UPDATE_SCAN` read-only UoW and a minimal `SubscriptionUpdateRecoveryScanCapability`.

The capability returns only:
- `bot_identity`
- `update_id`
- `user_id`
- `state`
- `received_at`

It must not return invoice payload, HMAC digest, payment profile, or unrelated user data.

The query is limited to `status='received'` and pages by ascending `user_id`, using the existing `(user_id, status, received_at, update_id)` index. Each page returns at most the oldest pending receipt per user, ordered within that user by `(received_at, update_id, bot_identity)`. The hard maximum page size bounds work. This user-keyset shape guarantees that one failed receipt can block only later receipts for that same user during the current cycle. Keyset pagination avoids holding a database transaction while applying T2.

The scan transaction ends before any T2 call. It acquires no user fence, payment lock, or external-operation lock and performs no writes.

### 3.2 Reuse the canonical T2 service

For each candidate, the worker calls the existing `apply_subscription_update(bot_identity, update_id, user_id)`. It must not duplicate HMAC, chain matching, sequence, consent, or fence logic.

Result handling:
- `processed` / `already_processed`: completed for T2.
- `needs_review`: terminal for automatic T2 retry; leave the evidence for operator review.
- transient/unknown exception: retain `received`; retry on a later cycle.
- missing or mismatched receipt: record a safe warning and do not synthesize a replacement event.

For a processed canceled receipt, invoke the existing `reconcile_canceled_subscription_operation` after T2, as the live handler does. The reconciliation remains local-only and idempotent.

### 3.3 No separate lease for the first SQLite implementation

Do not add a second RUNNING/lease state machine to the inbox.

Two workers may scan the same receipt. Both call the same T2 service. SQLite's current `BEGIN IMMEDIATE` serializes their write transactions; the first applies the receipt, and the second re-reads it as `processed` and returns `already_processed`. This is the current backend-specific serialization guarantee, not a future PostgreSQL guarantee.

This avoids duplicate ownership state, lease expiry recovery, fencing tokens, and a second lifecycle competing with the existing T2 receipt status. If/when a PostgreSQL adapter is implemented, it must prove equivalent per-user serialization and conditional processed-state transition before enabling multiple workers. Until then the service remains SQLite-only and fails closed on other backends.

### 3.4 Per-user ordering and failure isolation

Candidates are paged by ascending `user_id`, with only the oldest `received` receipt for each user in a page. Within one worker cycle:
- process the returned oldest receipt for each user;
- if T2 raises, leave that receipt `received`; later receipts for that user are naturally deferred to a later cycle;
- continue processing other users so one damaged receipt cannot starve the whole inbox;
- do not mark a receipt processed merely because it was attempted.

Use a bounded page size and bounded per-cycle work. Continue keyset pages using the last `user_id` until the cycle budget is reached. Each new cycle starts with no cursor, so additional receipts for a user and rows inserted during a previous scan are not permanently skipped.

### 3.5 Worker supervision and retry cadence

Start the recovery worker alongside polling and reminder worker under the existing process-level supervisor. A worker crash must be visible to the supervisor and must not silently disable recovery.

The worker uses a configurable, conservative polling interval and a bounded batch budget. T2 exceptions are logged with exception type and a correlation-safe receipt reference only; never log invoice payload, HMAC digest/key, or financial profile.

No durable attempt counter or retry cap is introduced in this first package. A persistent infrastructure/code failure remains visible as a repeated failed receipt and requires operator attention; it must not be silently discarded or automatically changed to `needs_review` without a domain basis. A later operational package may add durable retry scheduling and alert thresholds if needed.

## 4. Important crash window kept explicit

T2 application and `reconcile_canceled_subscription_operation` currently run in separate transactions. A process can crash after a canceled receipt is marked `processed` but before cancellation-operation reconciliation commits. A scanner restricted to `received` receipts cannot recover that second-stage gap.

Do not claim WP530 closes this gap. It needs a separately durable reconciliation-pending projection or an idempotent processed-canceled scan with a bounded retention/visibility policy. That follow-up must be designed against the ExternalOperation contract and the still-open receipt-retention policy; it must not infer that the provider cancellation request caused the incoming canceled event.

## 5. Required tests before enabling the worker

1. A T1 receipt survives a forced T2 database failure and is applied by the worker on the next cycle.
2. Restart between T1 and T2; a fresh worker finds and applies the pending receipt.
3. Two worker instances scan the same receipt concurrently; only one state transition occurs and the other observes `already_processed`.
4. A T2 failure for one user does not prevent other users from being processed.
5. A later receipt for the same user is not attempted after an earlier receipt fails in that cycle.
6. `needs_review` receipts are not automatically retried.
7. A blocked Authorization Fence is respected by the canonical T2 service; worker has no fence-bypass capability.
8. Pagination handles more than one page and does not expose raw invoice payload.
9. Worker shutdown cancels cleanly; unexpected worker termination is surfaced by the supervisor.
10. A processed canceled receipt is reconciled when the worker itself completes T2; the separate post-T2 crash window in section 4 remains explicitly tested/documented as an open follow-up.

Use independent database connections and deterministic barriers for concurrency tests; no `sleep()`-based race assertions.

## 6. Implementation sequence

- WP531: implement read-only scan capability, purpose-bound UoW, service pagination, and focused unit tests. No worker scheduling yet.
- WP532: implement worker orchestration, bounded retry loop, same-user failure isolation, and supervisor integration; add deterministic worker tests.
- WP533: address the processed-canceled reconciliation crash window with a durable, idempotent contract.
- WP534: audit SQLite/production startup and PostgreSQL parity gates; do not activate any worker in production without separate approval and runtime verification.

## 7. Boundaries

This document is the design baseline. WP531 implements only the read-only scan contract and SQLite adapter. The scan reuses the existing `(user_id, status, received_at, update_id)` index and existing inbox fields, so no schema migration or lease/attempt columns are required. The implementation returns one oldest pending receipt per user, paged by user ID; it does not globally sort users by receipt timestamp.

The scan adapter remains SQLite-only. PostgreSQL explicitly fails closed until a reviewed scan adapter and parity tests exist. No live database, Telegram, provider, Actions, production configuration, merge, or deployment is touched by the design or WP531.
