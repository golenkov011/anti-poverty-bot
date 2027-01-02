# G233 — Reminder Delivery, Consent Race and Ambiguous Telegram Outcome Audit

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Scope: read-only static review of reminder worker and persistence calls.

## Exact source baseline

- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`
- `main.py`: `64856fc238d3542f00304d78e63886ea6d90741c`

## Runtime topology

- `main.py::run_workers` starts polling and `reminder_worker(bot)` as separate asyncio tasks and supervises them as one process-level unit.
- Polling uses `handle_as_tasks=False`, serializing Telegram update handlers in that polling loop.
- This does not serialize the reminder worker with those handlers: reminder delivery continues in a separate task and calls storage functions independently.
- The worker loops once per 60 seconds.

## Ordinary reminder flow

In `commercial.py::reminder_worker` (lines 3635–3670):

1. Reads due user IDs through `get_due_reminders()`.
2. Re-checks privacy consent; if absent, disables reminders.
3. Re-checks active subscription; if absent, disables reminders.
4. Re-checks `is_reminder_due(user_id)`.
5. Calls Telegram `bot.send_message`.
6. Advances schedule after success.
7. On any exception in this block, logs the exception and also advances the schedule to avoid tight retry loops.

**Important:** a Telegram send timeout/connection loss may mean the message was delivered even though the client did not receive confirmation. The current exception path advances the reminder and does not persist whether the outcome was confirmed, rejected or unknown. This avoids immediate duplicate retries but can silently skip a reminder that was not delivered.

## Task reminder flow

In `commercial.py::reminder_worker` (lines 3671–3705):

1. Reads due task reminder records through `get_due_task_reminders()`.
2. Re-checks privacy consent and active subscription.
3. Re-checks `is_task_reminder_due(user_id, task_id)`.
4. Sets in-memory `delivery_attempted=True` immediately before `bot.send_message`.
5. On success, calls `advance_task_reminder`.
6. On exception before send attempt, it leaves the reminder eligible for a later poll.
7. On exception after the send attempt, it advances the reminder by design to avoid a likely duplicate after an ambiguous Telegram result.

This is a reasonable anti-spam mitigation, but it is not a durable delivery state machine: `delivery_attempted` exists only in worker memory and is lost on process restart.

## Storage boundary

The current persistence API includes:
- `get_due_reminders`, `is_reminder_due`, `advance_reminder`;
- `get_due_task_reminders`, `is_task_reminder_due`, `advance_task_reminder`;
- user reminder enable/disable and interval/timezone setters;
- task completion/reschedule and task reminder schedule updates.

The worker performs eligibility checks and then sends outside the storage transaction. No durable per-occurrence claim, fencing token, invocation marker, provider message receipt, or UNKNOWN/reconciliation record is visible in this flow.

## Findings

| ID | Priority | Finding | Required remediation/evidence |
|---|---|---|---|
| G233-F01 | HIGH | Consent/subscription checks and Telegram send are separate operations. | Serialize authorization through the approved user authorization fence; revoke/close committed before authorization must prevent send. |
| G233-F02 | HIGH | Due reminder can be read by multiple worker instances/processes without a durable occurrence claim. | Introduce unique occurrence identity and atomic lease/claim with owner, expiry and fencing; prove one claimant across two processes. |
| G233-F03 | HIGH | A send timeout is inherently ambiguous; ordinary reminder path advances even on all exceptions. | Persist RUNNING before provider call; classify definite rejection vs ambiguous outcome; ambiguous must become UNKNOWN and must not be blindly resent. |
| G233-F04 | HIGH | Task reminder's `delivery_attempted` flag is in-memory only. | Replace with durable invocation state and recovery after process restart. |
| G233-F05 | HIGH | Task completion/reschedule can race between the last eligibility check and Telegram send. | Authorization/claim transaction must verify task still open, current due occurrence and reminder enabled; completion/reschedule must fence stale claims. |
| G233-F06 | HIGH | Account close/revoke does not share a durable send fence with the independent worker. | Integrate reminder authorization and G34 close protocol without network I/O inside DB transactions. |
| G233-F07 | MEDIUM | The worker advances a recurring user reminder after any exception, including storage errors from post-send schedule advancement. | Distinguish provider outcome from local schedule-commit outcome; reconcile if Telegram accepted but local commit failed. |
| G233-F08 | MEDIUM | Reminder occurrence identity and retention policy are not established. | Owner/legal decision must define minimal evidence and retention; do not invent duration. |

## Required acceptance matrix

1. Revoke privacy consent before claim prevents Telegram send.
2. Disable reminders before claim prevents send.
3. Subscription expiry before claim prevents paid reminder send.
4. Task completion before claim prevents task reminder send.
5. Task reschedule before claim supersedes the old due occurrence.
6. Two workers claim the same occurrence: exactly one succeeds.
7. Process crash after durable claim but before invocation marker is recoverable without duplicate send.
8. Process crash after invocation marker but before Telegram response becomes UNKNOWN, not auto-retried.
9. Telegram definite rejection follows a bounded retry/terminal policy.
10. Telegram timeout after possible delivery is reconciled without blind duplicate send.
11. Telegram success followed by local schedule-commit failure is recoverable from the durable receipt.
12. Old worker with stale fencing token cannot advance or overwrite a newer occurrence.
13. SQLite and PostgreSQL satisfy the same semantics under two-session concurrency and rollback tests.
14. Account close and reminder send have deterministic fence precedence.
15. User opt-out remains available even after subscription expiry.

## Architecture alignment

The target design must keep separate:
- reminder schedule (when a reminder is due);
- occurrence/lease state (which worker owns this occurrence);
- user authorization and lifecycle close fence;
- external Telegram operation (attempt and evidence);
- delivery receipt and next schedule advancement.

Telegram network I/O must remain outside database transactions. A durable invocation marker must precede the external call. UNKNOWN must block automatic resend until authoritative evidence or an explicit safe policy resolves it. The exact relationship with generic ExternalOperation Option A and G34 must be proven before implementation.

## Non-actions

Documentation/static analysis only. No source/test/schema edits, compile, local test execution, GitHub Actions, DB/Neon access, Telegram/provider API calls, production changes, deployment, merge or PR workflow changes.
