# G475 — Reminder source-revision writer inventory

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline HEAD: 80bc219eba52d15dfecefe243a4eecf8c4280789
Status: read-only source audit and revision-contract refinement. No implementation approval implied.
Scope: all reminder/task schedule mutations found in the active SQLite runtime source files and their directly relevant USER_DATA capabilities.

## 1. Result

The revision contract can be narrower and more reliable than the three-counter proposal in G474:

- `user_reminders.schedule_revision`: monotonic revision of daily reminder settings and next occurrence.
- `task_reminders.schedule_revision`: monotonic revision of one task-reminder schedule, including enabled state, next_at and last_sent_at.
- `action_tasks.task_revision`: monotonic revision of task fields that affect reminder eligibility or message content, at minimum title, due_at and status.

This is three narrowly scoped counters, not a generic version framework. All begin at 1 for a newly created row. An effective mutation increments exactly the relevant counter(s) in the same transaction as the underlying write. A no-op must not increment.

The key correction to G474 is that task-reminder scheduling changes and task content/eligibility changes are separate domains. They must not be collapsed into one counter: the user's reminder interval can change without the task itself changing; a task can be completed or rescheduled without a change to the user's global reminder preferences.

## 2. Exact writer inventory

### A. user_reminders

| File / function | Current write | Revision requirement | Status |
|---|---|---|---|
| sqlite_user_data_reminder_capability.py / update_settings() | opt-out, opt-in, interval, timezone, daily_time; can update next_at | Increment schedule_revision only when persisted enabled/interval/timezone/daily_time/next_at semantics actually change | Current user-facing path |
| commercial_storage.py / update_reminder_settings_uow() | delegates to USER_DATA UoW | No independent counter logic here; capability owns it | Current user-facing wrapper |
| commercial_storage.py / set_reminders() | legacy direct enabled/next_at write | If retained, increment revision; migrate or prove unused before retirement | Legacy direct writer |
| commercial_storage.py / set_reminder_interval_hours() | legacy direct interval/next_at and task reminder next_at changes | Increment user revision; task schedule revisions for affected task reminders | Legacy direct writer |
| commercial_storage.py / set_reminder_timezone() | legacy direct timezone/next_at write | Increment user revision | Legacy direct writer |
| commercial_storage.py / set_reminder_daily_time() | legacy direct daily_time/next_at write | Increment user revision | Legacy direct writer |
| commercial_storage.py / advance_reminder() | legacy delivery schedule advancement | Replaced by ExternalOperation success finalization; increment only in atomic successful finalize | Legacy dispatch writer |
| commercial_storage.py / schema backfill | startup creates missing user_reminders columns/rows | Migration/backfill initializes revision deterministically; it is not a user event | Bootstrap path |

The current `/reminders` handler uses `update_reminder_settings_uow()`, not the legacy setters. The USER_DATA capability is therefore the active setting writer to migrate first. Keep opt-out behavior available after entitlement expiry or privacy revoke; the revision update must not accidentally make opt-out dependent on paid access.

### B. task_reminders

| File / function | Current write | Revision requirement | Status |
|---|---|---|---|
| commercial_storage.py / add_plan_tasks() | archives previous tasks, disables their reminders, inserts new tasks/reminders | Increment task_revision for archived task status changes; increment task reminder schedule_revision for disabling old rows; new rows start at 1 | Plan creation path; direct legacy DB transaction |
| sqlite_user_data_capabilities.py / complete_task_and_rebalance() | completes task, disables its reminder, may rebalance other tasks | Increment task_revision for completed task; task reminder schedule_revision for disabled reminder; increment both relevant counters for every rebalance update | Current /done USER_DATA path |
| sqlite_user_data_capabilities.py / reschedule_task() | changes due_at and resets reminder next_at/last_sent_at/enabled | Increment task_revision and task reminder schedule_revision atomically | Current /reschedule USER_DATA path |
| task_schedule.py / rebalance_overdue_tasks_in_transaction() | changes action_tasks.due_at, task_reminders.next_at and last_sent_at | Increment task_revision and task reminder schedule_revision on each successful CAS update | Shared scheduler used from USER_DATA path and legacy wrapper |
| sqlite_user_data_capabilities.py / carry_forward_archived_task() | inserts a new task and task_reminders row | Initialize both row revisions to 1; old archived task is not modified here | Current USER_DATA method |
| commercial_storage.py / carry_forward_archived_task() | same insert behavior through legacy transaction | Initialize both revisions to 1; old archived task unchanged | Legacy direct writer |
| sqlite_user_data_reminder_capability.py / update_settings() interval branch | changes next_at for already-sent open task reminders | Increment schedule_revision for each task_reminders row whose next_at actually changes; do not change action_tasks.task_revision | Current user-facing settings path |
| commercial_storage.py / set_reminder_interval_hours() | legacy equivalent of interval update | Same task reminder revision requirement | Legacy direct writer |
| commercial_storage.py / advance_task_reminder() | writes next_at and last_sent_at after a delivery attempt | Replaced by atomic ExternalOperation success finalization; increment schedule_revision only on confirmed success | Legacy dispatch writer |
| commercial_storage.py / complete_task() | legacy completion + reminder disable | Increment action task and task-reminder revisions | Legacy direct writer |
| commercial_storage.py / reschedule_task() | legacy due_at and reminder reset | Increment action task and task-reminder revisions | Legacy direct writer |
| commercial_storage.py / startup backfill | inserts missing task_reminders for open tasks | Initialize schedule_revision to 1; does not change action_tasks | Bootstrap path |

### C. action_tasks

| File / function | Current write | Revision requirement | Status |
|---|---|---|---|
| commercial_storage.py / add_plan_tasks() | archives old open/done tasks; inserts new task titles/due dates | Increment task_revision for rows whose status changes; new tasks start at 1 | Direct transaction; verify callers and authorization boundary before implementation |
| sqlite_user_data_capabilities.py / complete_task_and_rebalance() | status open → done | Increment task_revision on successful status CAS | Current /done path |
| sqlite_user_data_capabilities.py / reschedule_task() | due_at and schedule_locked change | Increment task_revision on successful due_at CAS | Current /reschedule path |
| task_schedule.py / rebalance_overdue_tasks_in_transaction() | due_at changes for overdue unlocked tasks | Increment task_revision only when the UPDATE CAS succeeds | Shared canonical calendar policy |
| sqlite_user_data_capabilities.py / carry_forward_archived_task() | inserts copied task with new due_at/title/status | Initialize task_revision to 1 | Current USER_DATA method |
| commercial_storage.py / carry_forward_archived_task() | same insert through legacy transaction | Initialize task_revision to 1 | Legacy direct writer |
| commercial_storage.py / complete_task() | legacy open → done | Increment task_revision on successful update | Legacy direct writer |
| commercial_storage.py / reschedule_task() | legacy due_at change | Increment task_revision on successful update | Legacy direct writer |

No title UPDATE was found in the inspected runtime writers. New task title is established on INSERT; if a future title-edit feature is added, it must increment task_revision. Do not add a generic task-content revision mechanism for fields that do not affect reminder eligibility or message text.

## 3. Revision semantics and atomicity

### user_reminders.schedule_revision
Increment on effective changes to:
- enabled;
- interval_hours;
- timezone_name;
- daily_time;
- next_at.

A setting update that changes interval/timezone/time and recalculates next_at is one revision increment, not multiple increments. An opt-out increments even when entitlement has expired, because disabling is an effective schedule change. Repeating the same setting without a semantic change is a no-op and must not increment.

A successful daily reminder finalization computes the next local daily occurrence using the existing timezone/DST policy and advances next_at plus schedule_revision in the same transaction as the ExternalOperation success transition and occurrence projection.

### task_reminders.schedule_revision
Increment on effective changes to:
- enabled;
- next_at;
- last_sent_at.

Interval changes can affect many task reminder rows; increment only rows whose next_at changes. Completion and plan archival increment when disabling a reminder. A successful task reminder finalization writes last_sent_at and next_at and increments once, atomically with the operation success transition.

The first reminder remains anchored to action_tasks.due_at. Repeats remain elapsed from the confirmed last_sent_at plus the current user interval. This preserves current product semantics.

### action_tasks.task_revision
Increment on effective changes to:
- title (if a future writer is introduced);
- due_at;
- status (open/done/archived/etc).

The task revision is captured with the occurrence and rechecked immediately before durable RUNNING. A task content/state change after materialization invalidates that occurrence. A reminder-settings-only change does not change task_revision.

### Occurrence capture
- USER occurrence captures user_reminders.schedule_revision.
- TASK occurrence captures task_reminders.schedule_revision and action_tasks.task_revision.
- delivery_key must include source kind, source ID, canonical scheduled_at and the captured relevant revision tuple.
- On successful finalize, the operation transition, occurrence projection, and expected-revision source advancement happen in one transaction.
- If the expected revision no longer matches, do not overwrite the newer schedule. Record a conflict/review outcome according to the already-approved ExternalOperation rules; do not resend.

## 4. Important migration and compatibility findings

1. Current user-facing reminder settings already use USER_DATA UoW. This is the clean first migration seam.
2. Current /done and /reschedule handlers already use USER_DATA UoW. Their SQLite paid-followup capability is the active task mutation seam.
3. `task_schedule.py` is shared by the USER_DATA capability and a legacy `commercial_storage.py::rebalance_overdue_tasks()` wrapper. Revision increments must be in the shared transaction algorithm or in an injected mutation callback, not duplicated in both callers.
4. `commercial_storage.py::add_plan_tasks()` still writes plan/task/reminder rows through `get_db()`. It also archives previous task rows and disables reminders. This is a material source writer and must be included in the eventual task-revision migration; do not assume all task mutations already pass through USER_DATA.
5. The legacy direct setters and task mutation helpers remain present. Their current production callers were not exhaustively proven absent by this audit. Keep them in the writer inventory until a repository-wide call-site check is available.
6. Startup backfills are distinct from user actions. They should initialize new revision columns to a documented baseline without pretending historical events have a known sequence.
7. There is no approved DDL/migration execution in this work. Adding columns, backfilling existing rows, triggers or changing schema is not authorized by this source audit.

## 5. Minimal design choice for the implementation proposal

Prefer application-owned revision increments in the same existing transaction rather than triggers:
- current writers are known and can be made explicit;
- trigger side effects would be harder to align with occurrence invalidation and test;
- the project already uses purpose-bound capability boundaries;
- one transaction remains the atomicity boundary.

However, this choice is conditional on a complete writer audit before implementation. If any writer outside the enumerated modules is found, either migrate it into the same capability or reject it from writing the protected columns. Do not use database triggers as a silent catch-all.

Avoid an additional generic `task_generation_revision`, `schedule_epoch`, or revision-history table. The three counters above are sufficient for the currently observed write model. No second delivery ledger is introduced.

## 6. Required tests before worker migration

### Counter correctness
- Every listed effective mutation increments the expected counter exactly once.
- No-op updates do not increment.
- Multi-field setting update increments user schedule revision once.
- Task interval update increments each affected task reminder revision once and leaves task_revision unchanged.
- Complete task increments task_revision and disables/increments its task reminder.
- Manual reschedule increments both task counters.
- Adaptive rebalance increments both counters only for rows whose due_at CAS succeeds.
- Plan replacement archives prior task/reminder rows with revision increments and initializes new rows at 1.
- Carry-forward creates new rows at 1 without mutating archived source task.
- Delivery finalization increments reminder schedule revision and task revision remains unchanged.

### Race correctness
- Settings update after occurrence materialization invalidates USER occurrence.
- Task reschedule after materialization invalidates TASK occurrence.
- Task completion after materialization invalidates TASK occurrence.
- Adaptive rebalance after materialization invalidates TASK occurrence.
- Interval change after task occurrence materialization invalidates only task reminder schedule snapshot, not task content snapshot.
- Two workers with the same captured revisions cannot both commit RUNNING for one occurrence.
- Stale worker cannot advance a newer revision or overwrite next_at/last_sent_at.
- If provider succeeded but expected source revision changed before finalize, no schedule overwrite and no automatic resend.

### Migration compatibility
- Existing rows receive deterministic baseline revisions.
- Startup backfill is idempotent and does not reset a non-default existing revision.
- Existing UTC/timezone/DST behavior is unchanged.
- First task notification remains due-date anchored; repeat remains last_sent_at + interval.
- SQLite and PostgreSQL use the same semantic contract, with backend-specific locking/CAS tests.

## 7. Open implementation gates

- Complete call-site audit for legacy direct writers and all SQL mutations across the repository.
- Decide exact baseline/backfill for pre-existing rows and whether schema version/migration runner supports additive defaults safely.
- Confirm task title is immutable in all existing user-facing flows; otherwise include the title writer in the counter plan.
- Design one occurrence materialization strategy that can safely operate with multiple workers; current process-local loop alone is not sufficient.
- Approve DDL/migrations separately from source/test implementation.
- Build PostgreSQL parity only after the actual runtime adapter and migration application path are separately authorized and available.

## 8. Non-actions

Read-only audit only. No source, tests, SQL, schema or migrations changed. No tests, compile, lint, GitHub Actions, live database, Telegram/provider, deployment or merge actions were performed.

Conclusion: the source shows two separate task-side version dimensions and one user-reminder version dimension. The revision increments must be owned by the exact existing transaction writers listed above. The next safe step is a repository-wide call-site audit for the remaining legacy direct writers, then a concise owner decision on this three-counter contract before any code or DDL is changed.
