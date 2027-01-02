# WP529 — Telegram subscription update delivery and retry audit

## Scope

Read-only trace of the live Telegram `subscription()` handler from update receipt through durable T1 persistence and fenced T2 application, including process startup and background workers.

## Live path

1. `commercial.py::subscription_updated` receives `BotSubscriptionUpdated`, the enclosing `Update`, and `Bot`.
2. It rejects unsupported provider states before persistence.
3. It calls `record_subscription_update` with `bot.id`, Telegram `update_id`, provider user ID, invoice payload, and state.
4. A conflicting duplicate identity is logged and returned without applying.
5. For inserted or identical duplicate receipts, it calls `apply_subscription_update`.
6. A canceled result may then call `reconcile_canceled_subscription_operation`.
7. Exceptions from both T1 and T2 are caught, logged by exception type, and not re-raised from the handler.

## Durable guarantees verified in source

- T1 writes a durable inbox row in the subscription-update inbox UoW before T2.
- The inbox row starts with status `received`.
- Duplicate `bot_identity/update_id` deliveries are compared against immutable identity fields; conflicting content is retained as conflict evidence rather than overwriting the original receipt.
- T2 runs in a separate fenced UoW: Authorization Fence first, payment scope second, then receipt/chain validation and application.
- A T2 transaction failure rolls back the application transaction; the existing test verifies the T1 receipt remains `received` and subscription/chain flags remain unchanged.
- `apply_subscription_update` is idempotent for a receipt already marked `processed`.

## Critical recovery gap

The active handler catches a T2 exception and returns normally. The T1 receipt therefore remains durably `received`, but no app-owned retry worker or startup recovery loop for subscription-update inbox rows was found in the inspected runtime path.

Evidence:
- `main.py` starts Telegram polling and `commercial.reminder_worker` only.
- `subscription_update_service.py` exposes T1 recording and single-receipt T2 application; it does not expose a batch drain/retry entry point.
- `SQLiteSubscriptionUpdateApplicationCapability.list_pending_updates(user_id=...)` is scoped to one user and is used inside T2 to detect earlier receipts for that user's chain. It is not a global pending-receipt scanner.
- The only active T2 invocation found in the inspected runtime path is the immediate call from `commercial.py::subscription_updated`.
- Because the handler catches the T2 exception, the polling dispatcher is not given an application exception to trigger handler-level retry. A later Telegram redelivery may cause another attempt, but the application has no durable guarantee that it will occur.

Consequence: a transient T2 failure can leave a valid receipt in `received` indefinitely if Telegram does not redeliver that update. This is a recovery/liveness gap, not evidence that T1 data is lost or that T2 partially committed.

## Additional observations

- If T1 persistence itself fails, the handler also catches the error and returns. There is no local durable receipt in that case; recovery depends on Telegram delivering the update again. This is distinct from the T1-success/T2-failure case.
- `handle_as_tasks=False` serializes handler execution in the main polling dispatcher, but does not provide a retry mechanism for a handler that catches its own exception.
- The current subscription-update capability is explicitly SQLite-only and refuses non-SQLite backends. PostgreSQL runtime parity remains a separate blocker.
- The bot's startup worker supervisor currently knows about polling and reminder worker only; no subscription inbox worker is registered.
- No network I/O occurs inside the inspected T1/T2 database UoWs.

## Recommended next package

WP530 should design and implement a durable, bounded recovery worker for T1 receipts left in `received`:
- enumerate candidates without requiring a caller-supplied user ID;
- claim/lease work safely so multiple workers cannot race;
- resolve each receipt to its owning user without exposing invoice payloads;
- invoke the same fenced T2 path, preserving existing ordering and idempotency;
- distinguish retryable storage/provider-independent failures from terminal `needs_review`;
- bound batch size, attempts, and backoff; preserve UNKNOWN/ambiguous receipts rather than discarding them;
- supervise worker lifecycle alongside polling and reminders;
- add deterministic tests for crash after T1, T2 transient failure, restart recovery, duplicate worker claims, fence blocking, and already-processed replay;
- define whether PostgreSQL support is required before enabling the worker in production.

Do not simply mark old receipts processed or retry indefinitely. No retry policy, lease schema, retention window, or PostgreSQL adapter was approved by this audit.

## Change boundary

Documentation only. No application source, tests, SQL, schema, migration, database, Neon, Infrlo, Telegram API, payment provider, production configuration, merge, or deployment was changed. No tests or GitHub Actions were run.
