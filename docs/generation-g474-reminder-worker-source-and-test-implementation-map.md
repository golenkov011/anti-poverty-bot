# G474 — Reminder worker source and test implementation map

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline HEAD: 31c28e4508cc3ff232a9b663a95036be01d3ed3d
Status: source-level implementation map only; no implementation approval implied.
Architecture authority: G469; supporting audits G238–G248, G251, G265, G402-A, G468–G473.

## 1. Executive conclusion

The active runtime path is concentrated in commercial.py::reminder_worker(), started by main.py::run_workers(). It currently uses legacy read/check/send/advance helpers in commercial_storage.py. The two reminder types have materially different exception behavior. The worker is one process-local asyncio task, not a distributed singleton.

The smallest safe migration is not a wholesale rewrite of commercial.py or commercial_storage.py. It is a sequence of narrow, reversible slices:
1. establish source revision semantics and occurrence identity;
2. add a purpose-bound REMINDER_DISPATCH UoW and occurrence-only capability;
3. connect the canonical ExternalOperation lifecycle without changing its state machine or widening the PAYMENT adapter;
4. migrate ordinary reminders;
5. migrate task reminders;
6. retire the legacy dispatch helpers only after all callers and tests are migrated.

A hard prerequisite remains: the exact source revision values do not currently exist as monotonic revision columns in user_reminders/action_tasks/task_reminders. Timestamps and event rows alone must not be silently promoted into a revision counter.

## 2. Exact runtime call graph

### Startup
- main.py::run_workers() starts polling and reminder_worker(bot) as separate asyncio tasks.
- main.py owns process supervision; it does not establish a cross-process worker lease.
- commercial.py::reminder_worker() polls every 60 seconds.

### Ordinary daily reminder
- commercial_storage.py::get_due_reminders()
- commercial_storage.py::authorize_paid_followup_delivery() (legacy wrapper; its UoW path must be traced/replaced by the new composed dispatch transaction)
- commercial_storage.py::is_reminder_due()
- commercial.py calls bot.send_message()
- commercial_storage.py::advance_reminder()

Current failure hazard: the ordinary reminder exception handler calls advance_reminder() for any exception, including errors before Telegram invocation. This can suppress an unsent reminder.

### Task reminder
- commercial_storage.py::get_due_task_reminder_candidates() selects only identifiers.
- commercial_storage.py::authorize_paid_followup_delivery()
- commercial_storage.py::get_task_reminder_delivery_snapshot() via USER_DATA UoW
- commercial.py calls bot.send_message()
- commercial_storage.py::advance_task_reminder()

Current failure hazard: delivery_attempted becomes true immediately before send_message(); every exception after that point advances the schedule, even if the provider outcome is ambiguous. There is no durable per-occurrence provider result.

### Source mutations that race with delivery
- Settings: sqlite_user_data_reminder_capability.py::update_settings() and legacy commercial_storage.py setting functions.
- Task completion: SQLiteUserDataPaidFollowupCapability.complete_task_and_rebalance() and legacy commercial_storage.py::complete_task().
- Task reschedule: SQLiteUserDataPaidFollowupCapability.reschedule_task() and legacy commercial_storage.py::reschedule_task().
- Task schedule adaptation: task_schedule.py::rebalance_overdue_tasks_in_transaction().
- Task reminder interval changes: reminder settings capability and legacy commercial_storage.py::set_reminder_interval_hours().

The current worker and these source writers do not share one dispatch transaction/fence lock hierarchy.

## 3. Exact source and target file map

| File | Current responsibility | Required change in approved implementation phase |
|---|---|---|
| reminder_repository.py | DTO + Protocol with independent ReminderLease and delivery states | Replace with occurrence-only identity/schedule/source DTO and minimal repository Protocol; no provider lease, attempt, send result or recovery state |
| transaction_uow.py | TransactionPurpose, composed UoWs and capability Protocols | Add REMINDER_DISPATCH purpose, narrow composed UoW and reminder-specific capability Protocols |
| transaction_manager.py | Builds USER_DATA/payment/lifecycle UoWs | Add one factory with exact runtime type checks and no broad capability leakage |
| sqlite_transaction_session.py | Purpose-bound SQLite session and injected capability builder | Add REMINDER_DISPATCH session method and exact return-shape validation |
| SQLite capability builder module | Builds per-purpose SQLite capabilities | Compose Fence, occurrence adapter and reminder-scoped ExternalOperation adapter on one connection/order tracker |
| sqlite_transaction_lock_order.py | Existing transaction lock-order state | Extend only with the minimum occurrence/operation/source order; reject reverse-order acquisition |
| external_operation_coordinator.py | Canonical state transitions and *_in methods | Reuse caller-owned methods; add only a narrow reminder scope adapter if the current user-scope rules cannot express it without fabricated product context |
| external_operation_repository.py | Generic persistence Protocol | Reuse operation identity, claim, transition, expire, reconcile and audit contracts; do not broaden PAYMENT adapter |
| commercial.py | Active worker, provider send, user/task message copy | Replace worker orchestration with occurrence → fence/UoW → durable RUNNING → Telegram → evidence-based finalize; keep Russian copy and commands |
| commercial_storage.py | Legacy due/check/advance helpers and source schedule functions | Retain preference/schedule behavior where needed; stop using legacy dispatch read/check/advance path only after both workers migrate |
| sqlite_user_data_reminder_capability.py | Reminder preferences | Preserve in USER_DATA; no queue/dispatch responsibilities |
| sqlite_user_data_capabilities.py | Paid-follow-up/task content and task writers | Reuse exact eligibility rules; add only narrowly scoped reminder dispatch source reads/writes rather than exposing broad paid-follow-up API |
| main.py | Process supervision | Keep supervision; later rollout must enforce one active worker per database until durable distributed claiming is proven |
| postgres_transaction_session.py | Injected PG capability builder | Add matching purpose/session contract in a separately approved PG parity slice; no PG adapter currently proven |

## 4. Source revision gap — must be resolved before occurrence adapter

Current SQLite schema declarations:
- user_reminders: user_id, enabled, next_at, updated_at, interval_hours, timezone_name, daily_time.
- task_reminders: task_id, user_id, enabled, next_at, last_sent_at.
- action_tasks: task_id, user_id, title, due_at, status, created_at, completed_at, schedule_locked, plan_id, supersedes_task_id.
- task_schedule_events: append-style old_due_at/new_due_at/source/created_at rows.

No monotonic reminder_schedule_revision or task_schedule_revision column was found in these declarations.

Consequences:
- updated_at is not a safe monotonic revision token: multiple setting writes can share a timestamp precision boundary, and it is a general updated timestamp rather than a dedicated compare-and-swap counter.
- next_at is a schedule value, not a revision. It can return to an earlier value and does not distinguish all schedule edits.
- task_schedule_events is history, but the inspected schema has no per-task sequence/version field and not every automatic task rebalance is necessarily represented as a manual schedule event.
- last_sent_at is product schedule history and must not become provider-effect state.

Before DDL/source implementation, choose a minimal monotonic source revision contract:
1. user_reminders.schedule_revision increments atomically for every effective setting/schedule mutation that changes eligibility or next_at;
2. task_reminders.schedule_revision increments atomically for every effective task reminder schedule mutation;
3. action_tasks.task_revision increments atomically for changes to message-relevant or eligibility-relevant task fields (at minimum title, due_at, status/ownership lifecycle);
4. occurrence stores captured schedule_revision and task_revision where applicable; finalization uses expected-revision CAS.
Do not add all three blindly: first verify every writer and decide whether task_reminders.schedule_revision can be the sole task reminder schedule token while action_tasks.task_revision protects task content/state. Exact DDL and migrations require separate approval.

## 5. Minimal occurrence contract

One reminder_deliveries row is the durable occurrence identity/projection, not another provider-operation journal.

Required immutable or compare-and-swap fields:
- occurrence_id;
- delivery_key unique across source kind + source ID + canonical scheduled timestamp + source revision(s);
- user_id;
- source_kind (USER or TASK);
- source_id (user ID for user reminder, task ID for task reminder);
- scheduled_at;
- schedule_revision;
- task_revision for TASK;
- external_operation_id, set once and immutable;
- occurrence lifecycle only: ACTIVE, SUPERSEDED, CANCELLED (and a minimal materialization state only if required).

Forbidden in reminder_deliveries:
- provider lease token/owner/expiry/fencing version;
- attempt count or retry state;
- RUNNING, SENT, FAILED, UNKNOWN or NEEDS_REVIEW;
- Telegram message/receipt payload;
- provider recovery authority.

ExternalOperation alone owns all provider-effect status, lease/fencing, outcome, UNKNOWN/NEEDS_REVIEW, recovery and audit.

## 6. Lock order and transaction phases

The target order is Fence → ReminderOccurrence → ExternalOperation → source schedule/task rows. The lock-order implementation must prove this exact order and reject attempts to acquire the fence after another resource.

1. Materialize: bounded due-source scan; create/resolve deterministic occurrence identity. Do not send.
2. Prepare/claim: open REMINDER_DISPATCH UoW; lock Authorization Fence; lock occurrence; revalidate consent, entitlement, opt-in and source revisions; prepare/get one ExternalOperation; claim it; set immutable occurrence link; commit.
3. Dispatch authorization: new UoW; repeat fence/occurrence/source checks; verify exact operation lease; transition ExternalOperation to RUNNING and persist audit; commit.
4. Provider effect: call Telegram only after RUNNING commit and with no DB transaction open.
5. Finalize: new UoW; apply verified result to the same ExternalOperation; on confirmed success only, atomically project occurrence completion and CAS-advance the exact source schedule revision. Unknown outcome never advances as delivered and never auto-resends.

A blocked/missing fence before RUNNING prevents the provider call. If RUNNING committed and Telegram result becomes uncertain, preserve UNKNOWN/NEEDS_REVIEW and do not dispatch again without verified reconciliation.

## 7. Migration slices and tests

### Slice 0 — contract tests and source revision design
Files: focused new tests and this source map; no runtime behavior change.
Tests:
- occurrence DTO has no provider lease/status/retry fields;
- delivery_key stable for identical source/revision/scheduled_at and changes for a new revision;
- user/task source revision semantics cover every writer;
- no fabricated product generation context.
Gate: owner approves exact source/test scope and any DDL scope separately.

### Slice 1 — REMINDER_DISPATCH UoW shape
Files: transaction_uow.py, transaction_manager.py, sqlite_transaction_session.py, SQLite capability builder, sqlite_transaction_lock_order.py, focused transaction tests.
Tests:
- only write REMINDER_DISPATCH may build the set;
- all other purposes reject reminder capabilities;
- exact type checks and no payment/product/raw-connection leakage;
- missing/blocked fence fails closed;
- Fence must be first lock; reversed lock order rejected;
- one connection/one transaction; rollback atomicity.
Do not wire Telegram worker in this slice.

### Slice 2 — SQLite occurrence storage
Files: reminder_repository.py, new narrow SQLite occurrence capability/builder, approved SQLite DDL artifact, focused tests.
Tests:
- concurrent materialization of same delivery_key yields one occurrence;
- external_operation_id link can be set once and never replaced;
- schedule/task revision changes supersede old occurrence;
- occurrence never owns provider lease/outcome;
- transaction rollback removes partial occurrence/link;
- opt-out/completion/reschedule invalidates old occurrence.

### Slice 3 — reminder-facing ExternalOperation capability
Files: narrow capability Protocol/builder and SQLite implementation; coordinator adapter only if required; focused tests.
Tests:
- exactly one operation per occurrence;
- claim/RUNNING CAS and fencing;
- only committed RUNNING permits provider invocation;
- audit and operation transition atomic;
- expired CLAIMED release only with proof not started;
- expired RUNNING becomes UNKNOWN;
- UNKNOWN/NEEDS_REVIEW cannot be automatically claimed/resubmitted;
- PAYMENT adapter rejects non-PAYMENT unchanged.

### Slice 4 — ordinary daily reminder worker
Files: commercial.py, small worker/service module only if the existing module boundaries demand it, source schedule capability.
Tests:
- no send when consent/paid access/opt-in/fence blocked;
- no send before RUNNING commit;
- provider success advances schedule only in same finalize transaction;
- provider exception/timeout does not blindly advance or resend;
- timezone/daily wall-clock/DST behavior unchanged;
- settings edit during claim invalidates stale occurrence.

### Slice 5 — task reminder worker
Files: commercial.py, task source capability and minimal source writers.
Tests:
- task ownership/open status/title/due date revision checked at dispatch;
- complete/archive/carry-forward/reschedule between claim and RUNNING blocks stale send;
- stale worker cannot overwrite newer due_at/next_at;
- first reminder remains anchored to due_at;
- repeats remain elapsed interval from confirmed last send;
- changing interval preserves last_sent_at + new interval semantics;
- task success updates last_sent_at only after confirmed delivery.

### Slice 6 — cross-process and backend parity
Tests:
- two independent SQLite sessions racing materialize/claim/RUNNING;
- crash before RUNNING can be safely reclaimed;
- crash after RUNNING becomes UNKNOWN and is not resent;
- Telegram accepted then DB finalization failure is recoverable without duplicate send;
- two PostgreSQL sessions exercise equivalent CAS/locking behavior.
PG adapter/schema/DB execution are separate approvals; G395 DDL remains design-only until explicitly authorized.

### Slice 7 — retire legacy dispatch path
Only after all worker callsites migrated and exact focused + full suite pass:
- remove unused get_due_reminders/is_reminder_due/advance_reminder and task counterparts, if no other callers remain;
- remove old ReminderLease/ReminderDeliveryState APIs and tests only after reference search proves no remaining caller;
- keep settings and source schedule APIs still used by commands and task writers;
- preserve rollback path until controlled worker rollout is approved.

## 8. Required acceptance and rollout gates

- One source revision and one occurrence identity per scheduled event.
- One ExternalOperation per occurrence.
- One durable RUNNING boundary before any Telegram send.
- No DB transaction held over Telegram I/O.
- Fence-first lock order, same user throughout, no fabricated generation_id.
- Two workers cannot dispatch the same occurrence.
- UNKNOWN never automatically resends.
- Schedule advances only on confirmed success and expected revision CAS.
- All existing reminder copy, commands, timezone, daily time, interval and task due-date behavior preserved.
- One active worker per DB until distributed claim and deployment topology are proven.
- SQLite and PostgreSQL parity tests actually executed before claiming parity.
- No production rollout, DB migration, Telegram calls or worker activation without separate explicit approval.

## 9. Non-actions

This commit is documentation only. No application source, tests, SQL, schema or migrations were changed. No tests, compile, lint, GitHub Actions, live database, Telegram/provider, deployment or merge actions were performed.

Conclusion: the exact worker call graph and file map are now grounded. The remaining design blocker before implementation is a monotonic revision contract across reminder settings and task schedule/content writers. Once that is decided, the implementation can proceed in small testable slices without duplicating ExternalOperation or breaking the existing reminder UX.
