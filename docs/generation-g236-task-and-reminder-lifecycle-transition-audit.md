# G236 — Task and Reminder Lifecycle Transition Audit

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Type: read-only static source review.

## Exact source baseline

- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17`
- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `bot.py`: `e1e035661546697cdfb589c70104fbf21d64ebe9`

The `commercial_storage.py` hash above must be interpreted exactly as the GitHub blob SHA from the branch fetch; no local checkout or runtime was used.

## Scope

Reviewed source paths that create, rebuild, complete, reschedule, adapt, carry forward, enable/disable, backfill, revoke and delete task/reminder rows. Compared task state changes with corresponding `task_reminders` changes and the user-level `user_reminders` delivery gate.

This is static code evidence only. No tests, SQL execution, live DB catalog inspection or Telegram send was performed.

## Transition map

| Transition | Task mutation | Reminder mutation | Transaction boundary / observation |
|---|---|---|---|
| Initial diagnostic plan finalization | Existing open/done tasks become archived/archived_done; new open tasks inserted | All task reminders for user disabled; new task reminders inserted enabled with each task due time | Same `finalize_diagnostic()` transaction, including plan revision and diagnostic link |
| Manual plan rebuild | Same archive-and-replace pattern | Old reminders disabled; new task reminders inserted | Same `add_plan_tasks()` transaction |
| Task completion | Open task becomes done | Corresponding task reminder disabled only if task update affected one row | Same `complete_task()` transaction |
| Manual reschedule | Open task due date changed; `schedule_locked=1`; schedule event inserted | Reminder upserted enabled with new due time; `last_sent_at=NULL` | Same `reschedule_task()` transaction; task update uses previous due date as optimistic condition |
| Automatic overdue rebalance | Eligible open/unlocked task due date changed conditionally | Matching reminder `next_at` updated and `last_sent_at` cleared; schedule event inserted | Same caller transaction in `rebalance_overdue_tasks()`; conditional task update must affect one row before reminder update |
| Carry forward archived task | New open successor inserted with `supersedes_task_id`, current plan ID and locked schedule | New enabled reminder inserted for successor due time | Same `carry_forward_archived_task()` transaction; unique partial index on `supersedes_task_id` prevents multiple successors per source at schema level |
| Global reminders off/on | No task status changes | Only user-level `user_reminders.enabled` is toggled; task-level reminder rows remain as scheduled | Worker query/re-check joins to user-level enabled row, so user-level opt-out gates both reminder types |
| Privacy revoke / account delete | User task rows deleted | User task reminders and user reminder settings deleted | Same deletion transaction for each command; payment/subscription treatment remains separate |

## Positive controls confirmed in source

1. Both plan-generation paths archive prior open/done tasks and disable their task reminders before inserting the replacement plan's tasks and reminders.
2. Completion disables the task reminder only after a successful open-to-done state update.
3. Manual rescheduling updates task due time, schedule history and reminder schedule together. The task update is guarded by the previously read due time and open status.
4. Automatic rebalance updates reminder timing only after its conditional task update succeeds.
5. Carry-forward inserts the successor task and its reminder in one transaction. If reminder insertion fails, the connection transaction does not commit the task-only partial result.
6. Carry-forward's source-level partial unique index prevents two successor tasks from referencing the same archived source task, assuming the index is present in the live database.
7. User-level opt-out is checked by both due-task selection and immediate task eligibility re-check; leaving task-level rows enabled does not by itself bypass the parent user setting.
8. Both privacy revoke and account deletion remove `task_reminders`, `action_tasks` and `user_reminders` within their respective DB transaction.

## Findings

### G236-F01 — MEDIUM, no database-enforced relationship integrity in inspected DDL

The source initializer defines primary keys for `action_tasks`, `task_reminders` and `user_reminders`, but the reviewed declarations do not establish foreign keys for task/user ownership. Runtime queries join task reminders to tasks using both task ID and user ID, and the reviewed writers populate both fields. That is useful application-level protection, but it does not prove that the database rejects orphan or mismatched reminder rows.

**Evidence needed:** approved test-database catalog inspection and integrity queries; then SQLite/PostgreSQL parity tests for delete, archive, carry-forward and rollback. This finding is related to G235-F03, not a new claim about the live database.

### G236-F02 — MEDIUM, startup backfill creates task-level reminders independently of user opt-in row

Startup initialization backfills enabled task-reminder rows for every open task using `INSERT ... SELECT ... WHERE status='open' ON CONFLICT(task_id) DO NOTHING`. It does not filter on an enabled `user_reminders` row. Current due-list and immediate-check SQL join `user_reminders` with `enabled=1`, so this backfill alone does not deliver reminders to a user who has no enabled parent setting.

The behavior appears consistent with a model where task schedules are prepared independently and user-level opt-in is the final delivery gate. However, the intended behavior after a user later opts in should be explicitly accepted: overdue open-task reminders may become eligible immediately. No runtime test was run.

### G236-F03 — MEDIUM, global opt-out preserves task-level schedules

`set_reminders(user_id, False)` disables the parent `user_reminders` row but does not disable every `task_reminders` row. Both task due-list and immediate eligibility queries require an enabled parent row, so the current worker cannot deliver while opted out. Re-enabling the parent setting makes still-open, still-enabled task reminders eligible again.

This is a coherent reversible opt-out model, not by itself a defect. Acceptance should explicitly confirm whether re-enabling may immediately surface already-overdue task reminders or whether they should be rescheduled first.

### G236-F04 — HIGH, worker delivery is not atomic with task lifecycle transitions

Even though task mutation and reminder schedule mutation are atomic with each other, the worker's final eligibility read and Telegram send are separate from completion, reschedule, archive, revoke and account-close transactions. A task may be completed or rescheduled after the worker's last eligibility check but before the Telegram request. The worker may therefore send a stale task reminder.

This is the G233 race, now tied to the exact lifecycle writer transitions. It requires a durable occurrence claim/fence and authorization protocol; changing schedule rows alone is insufficient.

### G236-F05 — HIGH, ambiguous delivery remains unrecorded across process restart

Task worker uses an in-memory `delivery_attempted` flag. If the process stops after Telegram may have accepted the send but before schedule advancement commits, restart loses that flag and the reminder can be eligible again. Conversely, after an exception the current worker advances the schedule to avoid duplicate delivery, even when Telegram may not have delivered the message.

This remains the G233 UNKNOWN/reconciliation gap. It is not fixed by atomic task/reminder schedule updates.

### G236-F06 — MEDIUM, carry-forward concurrency proof remains incomplete

The source-level unique partial index and same-transaction successor/reminder insertion are positive controls. However, no two-session SQLite/PostgreSQL test has proven that concurrent carry-forward requests produce exactly one successor and no orphan reminder. The index's presence in a live DB is also unverified.

### G236-F07 — LOW / PRODUCT DECISION, timezone and daily-time settings apply to the overview schedule, not initial task due dates

Task reminder first occurrence is created at the task's `due_at`. User timezone and daily-time changes recompute the ordinary overview schedule; they do not rewrite each task's first due occurrence. The interval setter updates repeat times for task reminders that already have `last_sent_at`, while unsent task reminders remain anchored to task due time.

The command response explicitly says first task notifications remain tied to task deadlines. This appears intentional, but product acceptance should confirm the distinction between local-time daily overview and due-date task notification.

## Required acceptance tests before implementation

1. Rebuild a plan: all old open/done tasks are archived, all old task reminders disabled, new task reminders enabled, and no partial state is committed on injected failure.
2. Complete task: reminder disabled in the same transaction; if task update affects zero rows, reminder is not disabled by that call.
3. Reschedule task: due time, reminder next time, cleared last-sent marker and history event commit together; stale optimistic update changes nothing.
4. Auto-rebalance: task due time and reminder due time move together; failed conditional task update does not modify reminder.
5. Carry-forward: one successor and one reminder; duplicate title or duplicate source successor creates no additional rows; injected reminder insert failure leaves no successor.
6. Two concurrent carry-forward requests: exactly one successor; SQLite and PostgreSQL parity.
7. Opt-out before due selection and between due selection/re-check: no send; re-enable behavior for overdue reminders is explicit.
8. Complete/reschedule/archive/revoke/close after worker's due read but before send authorization: stale send is blocked by the durable fence.
9. Crash before invocation marker is recoverable; crash after marker becomes UNKNOWN and is not automatically resent.
10. Telegram success followed by local schedule commit failure can be reconciled without duplicate send.
11. Orphan/mismatched reminder rows are rejected or safely ignored; live constraints are separately verified.
12. User-level and task-level reminder timing semantics are covered for interval, timezone and daily-time changes.

## Permission and release boundary

- No source/test/schema/DDL change was made or authorized by this document.
- No compile, local test, GitHub Actions, live DB/Neon inspection, Telegram/provider API, production, deployment, merge or PR workflow operation was performed.
- The source-level lifecycle writes are reasonably coordinated within their own transactions, but this does not establish race-free Telegram delivery or global lifecycle-close safety.
- G233 delivery-state gaps, G34 lifecycle integration, user authorization fence, live constraint verification and two-session concurrency tests remain release gates.
- Next safe work: build a precise task/reminder transition acceptance crosswalk and identify which existing tests already cover each invariant. Test authoring or execution remains outside this audit and requires the applicable separate approval.
