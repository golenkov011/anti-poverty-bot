# G238 — Reminder Worker Execution and Race-Window Callsite Audit

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Type: read-only static runtime/callsite audit.

## Exact source baseline

- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17`
- `main.py`: `64856fc238d3542f00304d78e63886ea6d90741c`
- `tests/test_commercial_storage.py`: `a79620fcdc5f456ae84ecab0b6ab106d29da63e7`
- `tests/test_postgres_integration.py`: `a5f09c7499cfe40c19d5d898bd32f70011e9590d`

## Scope

Trace the actual reminder worker from process startup through due-list queries, authorization/eligibility checks, Telegram send, schedule advancement and exception handling. Compare these callsites with the existing task/reminder storage tests and G233/G201/G203 contracts.

No runtime, Telegram, database, test or compile operation was performed.

## Runtime execution path

1. `main.py::main()` initializes storage and commercial schema.
2. It creates a single local coroutine pair: Telegram polling and `reminder_worker(bot)`.
3. `run_workers()` starts one asyncio task for polling and one for the reminder worker, waits for the first to finish, then cancels the other.
4. `dp.start_polling(..., handle_as_tasks=False)` serializes update handlers in this process, but the reminder worker is a separate asyncio task and can interleave with those handlers at every `await`.
5. The reminder worker loops every 60 seconds. It fetches ordinary due users, then due task reminders; each record is processed with independent DB calls around the Telegram request.

The source comment calls this a "Single-process daily reminder loop". This describes the local process topology only. No distributed lease, advisory lock or database singleton is present in the inspected worker path to prevent another bot process/replica from running the same worker against the same DB.

## Exact ordinary-reminder path

- Due selection: `commercial_storage.get_due_reminders()`, query filters `enabled=1 AND next_at<=now`.
- Consent: `has_privacy_consent(user_id)`.
- Entitlement: `get_subscription(user_id)`.
- Final due re-check: `is_reminder_due(user_id)`.
- External effect: `await bot.send_message(...)`.
- Local schedule mutation: `advance_reminder(user_id)`.

These are separate calls/transactions. No durable occurrence ID, claim, fencing token, invocation marker or provider result receipt is passed from one step to the next.

## Exact task-reminder path

- Due selection: `get_due_task_reminders()`, joins `task_reminders`, `action_tasks` and enabled `user_reminders`; requires open task and due reminder.
- Consent and subscription are re-read independently.
- Final eligibility re-check: `is_task_reminder_due(user_id, task_id)`.
- Message body uses the title and `due_at` captured by the initial due-list query.
- `delivery_attempted=True` is set immediately before `bot.send_message()`.
- Success: `advance_task_reminder(user_id, task_id)`.
- Exception after the flag is set: it also advances the reminder; exception before the flag leaves the due occurrence eligible for a later poll.

The `delivery_attempted` marker exists only in local Python memory for one loop iteration. It is not persisted and is lost on process restart.

## Findings

### G238-F01 — HIGH: one local worker is not a distributed single-worker guarantee

`run_workers()` starts one reminder worker in one process. It does not claim a global worker lease or guard the due rows with a database lock that remains valid through delivery. If two bot processes/replicas are ever active against the same database, both may read the same due occurrence and send it.

This is a latent deployment-topology risk, not evidence that multiple production replicas currently exist. The deployment topology was not inspected.

**Required proof:** deployment replica/singleton policy and a two-worker/two-session test. A code comment or one asyncio task per process is not sufficient as a cross-process guarantee.

### G238-F02 — HIGH: ordinary-reminder exception handler advances even before Telegram invocation

The ordinary reminder `except` block calls `advance_reminder(user_id)` unconditionally. The exception can occur during consent lookup, subscription lookup, final due re-check, Telegram send, or schedule advancement. Therefore a transient database/storage failure before the Telegram call can move the schedule forward and suppress an otherwise undelivered reminder.

This is broader than an ambiguous Telegram timeout: the current code does not distinguish pre-invocation storage failure from a provider call that may have been accepted.

### G238-F03 — HIGH: provider outcome and schedule advancement cannot be reconciled exactly

For ordinary reminders, both Telegram exceptions and schedule-advance exceptions flow into the same handler and trigger another advance attempt. For task reminders, an exception after `delivery_attempted=True` advances the schedule whether Telegram definitely rejected the send or may have accepted it before timeout.

There is no durable state representing NOT_STARTED, RUNNING, SENT, FAILED or UNKNOWN for a particular occurrence. After restart the process cannot determine whether a previous Telegram call was accepted.

### G238-F04 — HIGH: schedule update can race with a concurrent reschedule

`reschedule_task()` atomically changes `action_tasks.due_at` and `task_reminders.next_at` to the new requested date. After the worker's final due check and Telegram await, `advance_task_reminder()` updates the reminder to `now + interval` using only user/task IDs, enabled state and current task-open state. It does not compare the reminder's current `next_at` or task `due_at` with the occurrence the worker originally selected.

If a user reschedules the task while Telegram delivery is in flight, the worker's later advance can overwrite the newly scheduled reminder time. The task's new `due_at` remains unchanged, so the task and reminder schedules can diverge. This is a static race window; no concurrent runtime reproduction was attempted.

**Required acceptance:** stale worker completion must not overwrite a newer schedule revision. Use occurrence identity or expected due timestamp/version in the final conditional update.

### G238-F05 — MEDIUM: task message content can be stale even when final due re-check passes

The due-list result captures `title` and `due_at`; final `is_task_reminder_due()` checks only current existence, open status, enabled flags and whether current `next_at` is due. It does not compare current task title/due date or reminder revision with the captured message fields.

If a task is edited or moved to another still-overdue date between list and send, the final check may pass while the message body uses the old due-list values. The reviewed manual reschedule path normally sets a future date, but adaptive or concurrent state changes mean the general invariant is not enforced by the final query.

### G238-F06 — MEDIUM: authorization checks are separate and do not establish a send linearization point

Consent, active subscription, reminder enabled/due state and task open state are read in separate calls. A revoke, account close, subscription expiry, reminder opt-out or task transition can commit after the last check and before Telegram receives the request. The worker has no shared UserAuthorizationFence or durable send authorization marker.

The current checks reduce stale sends in the sequential case, but they do not prove the required race behavior from G201/G203.

### G238-F07 — MEDIUM: ordinary and task reminder failure semantics differ

- Ordinary reminder: any exception after due-list selection advances the schedule, including failures before Telegram invocation.
- Task reminder: exception before `delivery_attempted=True` leaves the occurrence due; exception after it advances.
- Both paths advance after a Telegram exception, even though the result may be ambiguous.
- Neither path records provider evidence or durable reconciliation status.

The two reminder classes therefore have different loss/retry behavior and neither has an evidence-based recovery contract.

## Coverage cross-reference

| Required behavior | Existing reviewed test evidence | Remaining gap |
|---|---|---|
| Due filtering and immediate sequential re-check | SQLite `test_task_reminders_follow_due_date_reschedule_and_completion`; PostgreSQL counterpart; `test_postgres_reminder_enable_due_recheck_advance_and_disable` | No concurrency across the final check and provider call |
| Schedule update after successful storage operation | SQLite/PostgreSQL task reminder lifecycle tests | No stale completion CAS after a concurrent reschedule |
| User opt-out and consent cleanup | SQLite reminder default/enable test and privacy erasure tests | No revoke/opt-out after final check but before send |
| Worker Telegram success/failure/timeout | No direct worker test found in reviewed test modules | Async worker harness and provider outcome simulation |
| Process restart after send ambiguity | No direct test found | Durable occurrence receipt and recovery |
| Two workers against same due occurrence | No direct test found | Distributed claim/lease/fencing test |
| Schedule advance failure after successful Telegram send | No direct test found | Evidence-based reconciliation without duplicate send |

The test files were read, not executed. This is a bounded test inventory; absence claims are limited to the two reviewed modules.

## Contract mapping and required implementation order

1. **Occurrence identity and durable delivery record:** define stable reminder occurrence identity, status, attempt/fence, provider evidence and expected schedule revision. This must not reuse a single mutable `next_at` value as the only identity.
2. **Authorization boundary:** integrate consent, entitlement, user-level reminder setting, task state and G34 close fence through the approved UserAuthorizationFence protocol. A committed authorization marker is the linearization point before Telegram invocation.
3. **Claim and invocation marker:** claim an occurrence atomically; persist RUNNING before provider call. Expired RUNNING becomes UNKNOWN, not auto-retry.
4. **External call:** Telegram call remains outside DB transaction.
5. **Evidence-based finalization:** confirmed success, definitive rejection and ambiguous timeout must produce distinct durable outcomes. UNKNOWN requires reconciliation; no blind resend.
6. **Schedule revision CAS:** only advance if the occurrence and expected schedule revision still match. A stale worker must not overwrite a manual reschedule, completion, archive, opt-out or close.
7. **Distributed execution:** either enforce a deployment-level singleton with evidence or implement database-backed claims safe across processes. A process-local task alone is insufficient.
8. **Tests:** unit tests for worker branch behavior; SQLite and PostgreSQL persistence tests; two-session claim/reschedule/revoke tests; crash injection around provider invocation and finalization.

This order is conditional on resolving G34 owner/legal gates, the global transaction/lock-order proof and concrete adapter/migration design. It does not authorize implementation.

## Permission and release boundary

- Documentation/static review only.
- No source/test/schema/DDL edits; no tests or compile run.
- No GitHub Actions, live DB/Neon inspection, Telegram/provider calls, production changes, deployment, merge or PR workflow operation.
- G233/G236/G237 delivery correctness gaps remain open.
- No new owner decision or implementation permission is inferred from this document or from the general instruction to continue.
