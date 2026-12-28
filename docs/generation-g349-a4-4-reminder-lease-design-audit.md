# Generation G349 — A4.4 reminder claim/lease design audit

Date: 2026-12-28

## Decision

Do not implement reminder claiming by repurposing `next_at` or `last_sent_at`. The current schema has no durable claim identity, lease expiry or attempt state. Advancing `next_at` before Telegram send would avoid concurrent duplicates but could silently lose reminders after a worker crash; advancing after send leaves the current duplicate-send race.

A safe durable claim/lease requires an additive schema change and a dedicated purpose-bound capability. This increment records the implementation boundary only; no DDL, migration or runtime change is made.

## Current behavior verified in source

- `get_due_reminders` and `get_due_task_reminders` read due rows without claiming them.
- `is_reminder_due` and `is_task_reminder_due` recheck eligibility but do not reserve the row.
- The worker then calls Telegram and only afterward advances `next_at`.
- Two workers can both pass the due check and send the same reminder.
- A crash after Telegram accepts a message but before local advancement can also cause a duplicate on retry.
- `user_reminders` stores only `enabled`, `next_at`, `updated_at`, interval and timezone settings.
- `task_reminders` stores only `task_id`, `user_id`, `enabled`, `next_at`, and `last_sent_at`.
- There is no claim token, lease deadline, delivery state or attempt identifier.

## Why a source-only workaround is unsafe

- Advancing `next_at` before the send creates at-most-once behavior but can lose a reminder if the worker crashes before contacting Telegram.
- Advancing `next_at` after the send preserves retry behavior but does not prevent concurrent workers from sending the same row.
- `last_sent_at` is not a safe lease field: it represents delivery history and cannot distinguish a successful send from a worker claim.
- A database transaction must not remain open across `bot.send_message`.
- Telegram send has no idempotency key in this application contract. A successful provider send followed by a lost response remains an ambiguous outcome; exactly-once delivery cannot be promised.

## Required next implementation boundary

Add a lease to both reminder scopes, preferably with:
- `claim_token` (opaque random identifier);
- `lease_expires_at`;
- `attempt_count` or a bounded attempt marker;
- optionally `last_attempt_at` distinct from `last_sent_at`.

The reminder capability should:
1. Acquire the user's Authorization Fence first.
2. Atomically verify current privacy consent, active subscription and reminder eligibility.
3. Claim one due row with a unique token and bounded lease.
4. Commit before the Telegram call.
5. Send outside the database transaction.
6. Finalize only when the exact claim token still matches.
7. On definite send failure, release or reschedule with bounded backoff.
8. On ambiguous timeout/lost response, record a reviewable state or apply a documented at-least-once/at-most-once policy; do not pretend exactly-once delivery.
9. Recheck consent immediately before sending. Revocation after the final check cannot recall an already authorized Telegram send.
10. Ensure disable, task completion, reschedule, privacy revoke and account close invalidate or safely fence outstanding claims.

SQLite needs a write-transaction claim using its serialized writer. PostgreSQL needs row-level locking (for example `FOR UPDATE SKIP LOCKED`) and equivalent atomic finalization. Both adapters require concurrent-claim tests.

## Approval boundary

The current user-approved A4 source/tests-only scope does not authorize schema changes or database migrations. Therefore:
- No schema or migration files were added.
- No database or production connection was used.
- No reminder worker behavior was changed.
- No Telegram call was made.

A4.4 implementation is blocked until an additive schema/migration boundary is explicitly approved. This is a real dependency, not an optional optimization.

## Related source

- `commercial_storage.py`: `get_due_reminders`, `is_reminder_due`, `advance_reminder`, `get_due_task_reminders`, `is_task_reminder_due`, `advance_task_reminder`.
- `commercial.py`: `reminder_worker`.
