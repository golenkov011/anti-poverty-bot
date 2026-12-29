# G476 — Repository-wide reminder/task writer call-site and migration audit

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline HEAD: e3df86046df35d5867d9c782b34451419d0874a5
Scope: read-only audit of all runtime Python source modules, reminder/task SQL writers, in-repository callers, and existing schema/migration path. Documentation only; no implementation approval implied.

## 1. Result

G475's three-counter contract remains the smallest adequate contract, but its writer inventory was incomplete. A repository-wide scan of all 49 non-test Python source modules found two additional active plan-replacement writers:

1. `SQLiteUserDataDiagnosticFinalizationCapability.finalize_diagnostic()` replaces the user's active task plan as part of diagnostic finalization.
2. `SQLitePaymentIntentCapability.create_premium_plan()` replaces the active plan after a verified premium payment.

Both archive existing tasks, disable existing task reminders, and insert new tasks/reminders. Both must participate in the same revision contract. This is material: migrating only the writers listed in G475 would leave stale reminder occurrences valid after a plan replacement.

The three counters remain:
- `user_reminders.schedule_revision`
- `task_reminders.schedule_revision`
- `action_tasks.task_revision`

No fourth generation/epoch counter or second delivery ledger is justified by the source found.

## 2. Audit method and coverage

The active branch was re-read at the baseline commit above. The recursive Git tree contains 49 non-test Python source modules. All 49 were scanned for:
- references to `action_tasks`, `task_reminders`, and `user_reminders`;
- legacy reminder/task helper definitions and calls;
- direct INSERT/UPDATE/DELETE SQL against the three protected tables;
- runtime call paths for plan replacement, task completion/rescheduling, carry-forward, reminder settings and reminder dispatch.

Tests, documentation and migration artifacts were not counted as runtime call sites. The scan found protected-table references concentrated in:
- `commercial_storage.py`
- `sqlite_user_data_reminder_capability.py`
- `sqlite_user_data_capabilities.py`
- `sqlite_user_data_diagnostic_finalization.py`
- `sqlite_payment_capabilities.py`
- `task_schedule.py`

Other source modules either call the public capability/service boundary or contain no protected-table references. This is a static source audit, not a dynamic proof against runtime monkey-patching or external imports.

## 3. Complete writer and caller inventory

### A. user_reminders

| Writer | Caller / path | Classification | Revision obligation |
|---|---|---|---|
| `SQLiteUserDataReminderSettingsCapability.update_settings()` | `commercial_storage.update_reminder_settings_uow()`; current reminder settings use USER_DATA UoW | Active settings writer | Increment once when the effective enabled/interval/timezone/daily_time/next_at state changes; no-op does not increment |
| `commercial_storage.set_reminders()` | No caller found in the 49 runtime source modules | Legacy callable writer | If retained, increment; otherwise retire only after compatibility/test references are checked |
| `commercial_storage.set_reminder_interval_hours()` | No caller found in the 49 runtime source modules | Legacy callable writer | Increment user revision once; increment each affected task reminder revision whose next_at changes |
| `commercial_storage.set_reminder_timezone()` | No caller found in the 49 runtime source modules | Legacy callable writer | Increment user revision once on effective change |
| `commercial_storage.set_reminder_daily_time()` | No caller found in the 49 runtime source modules | Legacy callable writer | Increment user revision once on effective change |
| `commercial_storage.advance_reminder()` | Imported by `commercial.py`; called from `reminder_worker()` after send and in its exception path | Active legacy dispatch writer | Must be replaced by expected-revision source advancement in the atomic ExternalOperation success-finalization path; never advance merely because an exception occurred |
| Startup schema/backfill | `main.main()` calls `init_commercial_db()` before workers start | Bootstrap writer | New rows need baseline revision 1; migration/backfill must be idempotent and not pretend to be a user mutation |

Source evidence:
- Settings capability: `sqlite_user_data_reminder_capability.py::update_settings()`, especially the opt-out update and insert/upsert branches (lines 116–230).
- Daily dispatch call sites: `commercial.py::reminder_worker()` calls `advance_reminder()` after send and again from the exception handler (lines 4259–4295).
- Startup: `main.py` invokes `init_db()` and `init_commercial_db()` before creating the Telegram bot and workers (lines 41–50).

Opt-out must remain available after entitlement expiry or privacy revocation. A revision implementation must not accidentally make opt-out dependent on paid access.

### B. task_reminders and action_tasks

| Writer | Caller / path | Classification | Revision obligation |
|---|---|---|---|
| `SQLiteUserDataPaidFollowupCapability.complete_task_and_rebalance()` | Current `/done` handler through USER_DATA UoW | Active task mutation | Task revision on successful open→done; task-reminder revision on effective disable; rebalance revisions on successful CAS updates |
| `SQLiteUserDataPaidFollowupCapability.reschedule_task()` | Current `/reschedule` handler through USER_DATA UoW | Active task mutation | Increment task and reminder revisions atomically when due date/reminder schedule changes |
| `SQLiteUserDataPaidFollowupCapability.rebalance_overdue_tasks()` | Current `/calendar` handler through USER_DATA UoW | Active task mutation | Shared scheduler increments both revisions only when the due_at CAS succeeds |
| `SQLiteUserDataPaidFollowupCapability.carry_forward_archived_task()` | Current `/carry_task` handler through USER_DATA UoW | Active task creation | New task and reminder revisions start at 1; archived source remains unchanged |
| `SQLiteUserDataReminderSettingsCapability.update_settings()` interval branch | Current reminder settings UoW | Active reminder schedule mutation | Increment task reminder revision for each row whose next_at changes; do not increment task revision |
| `task_schedule.rebalance_overdue_tasks_in_transaction()` | Called by USER_DATA capability and legacy `commercial_storage.rebalance_overdue_tasks()` wrapper | Shared writer | Keep revision increments in this shared transaction algorithm, not duplicated in callers |
| `SQLiteUserDataDiagnosticFinalizationCapability.finalize_diagnostic()` | `bot.py` final questionnaire handler → `commercial_storage.finalize_diagnostic()` → `uow.diagnostic_finalization.finalize_diagnostic()` | **Additional active plan-replacement writer missed by G475** | Increment task revision for every prior task whose status changes to archived/archived_done; increment reminder revision for every reminder actually disabled; new task/reminder rows start at 1 |
| `SQLitePaymentIntentCapability.create_premium_plan()` | `commercial.py::_ensure_premium_plan_for_payment()` → `payment_confirmation_service.create_premium_plan_for_payment()` → PAYMENT/FINALIZE UoW settlement capability | **Additional active plan-replacement writer missed by G475** | Same archival/disable/new-row obligations as diagnostic finalization, inside the existing payment transaction |
| `commercial_storage.add_plan_tasks()` | No caller found in the 49 runtime source modules | Legacy callable plan-replacement writer | If retained, apply the same archival/disable/new-row revisions; do not treat as the active paid-plan writer |
| `commercial_storage.complete_task()` | No caller found in the 49 runtime source modules | Legacy callable task writer | If retained, increment task revision and reminder revision on effective disable |
| `commercial_storage.reschedule_task()` | No caller found in the 49 runtime source modules | Legacy callable task writer | If retained, increment both task and reminder revisions |
| `commercial_storage.carry_forward_archived_task()` | No caller found in the 49 runtime source modules | Legacy callable task creator | If retained, initialize both new-row revisions to 1 |
| `commercial_storage.advance_task_reminder()` | Imported by `commercial.py`; called after task reminder send and after a send attempt raises | Active legacy dispatch writer | Replace with atomic ExternalOperation success finalization; increment reminder revision only on confirmed success |
| Startup task-reminder backfill | `init_commercial_db()` inserts missing reminders for open tasks | Bootstrap writer | New reminder rows start at revision 1; idempotent insert must not reset existing revisions |

Additional source evidence:
- Diagnostic plan replacement: `sqlite_user_data_diagnostic_finalization.py::finalize_diagnostic()` updates all current tasks to archived states, disables reminders for the user, and inserts the new plan (lines 198–231). The caller chain is `bot.py` final questionnaire handler → `commercial_storage.finalize_diagnostic()` → USER_DATA UoW capability.
- Paid plan replacement: `sqlite_payment_capabilities.py::SQLitePaymentIntentCapability.create_premium_plan()` verifies consent/payment/subscription, archives the previous plan, disables reminders, and inserts the new plan (lines 1233–1360). It is reached through `payment_confirmation_service.create_premium_plan_for_payment()` and `commercial.py::_ensure_premium_plan_for_payment()`.
- Current task mutations and carry-forward: `sqlite_user_data_capabilities.py` (lines 662–828).
- Shared adaptive scheduler: `task_schedule.py::rebalance_overdue_tasks_in_transaction()` (lines 13–90). It updates `action_tasks.due_at` with a compare-and-set predicate and then updates the matching reminder schedule only after a successful rowcount.
- Task reminder dispatch: `commercial.py::reminder_worker()` calls `advance_task_reminder()` after successful send and from the exception handler after a send attempt (lines 4296–4334).

### C. Legacy caller closure

The scan found the following in-repository status:

- `advance_reminder()` and `advance_task_reminder()` are not dead code: the current reminder worker imports and calls them.
- `set_reminders()`, `set_reminder_interval_hours()`, `set_reminder_timezone()`, and `set_reminder_daily_time()` have definitions but no caller in the 49 runtime source modules.
- `commercial_storage.add_plan_tasks()`, `complete_task()`, `reschedule_task()`, `rebalance_overdue_tasks()`, and `carry_forward_archived_task()` have definitions but no caller in the 49 runtime source modules. Current user-facing task actions use USER_DATA capabilities.
- The absence of an in-repository runtime caller does not prove that an external script, downstream import, or test does not use a public helper. Retirement requires checking tests and documented compatibility before deletion.
- No task-title UPDATE writer was found. New task titles are set on INSERT. If a title-edit feature is added, it must increment `action_tasks.task_revision`.

## 4. Corrected revision rules

### `user_reminders.schedule_revision`
- Increment once for an effective change to enabled, interval_hours, timezone_name, daily_time or next_at.
- A multi-field update that recalculates next_at is one revision increment.
- No-op updates do not increment.
- Opt-out increments when it changes enabled from true to false, even without paid entitlement.
- Successful daily delivery advances next_at and revision atomically with the ExternalOperation success transition and occurrence projection.

### `task_reminders.schedule_revision`
- Increment for an effective change to enabled, next_at or last_sent_at.
- Interval changes increment only affected reminder rows whose next_at changes.
- Completion, plan archival and diagnostic/premium plan replacement increment when they actually disable a reminder.
- Successful task delivery updates last_sent_at and next_at and increments once, atomically with confirmed ExternalOperation success.
- A task reminder schedule update must not increment `action_tasks.task_revision` unless task content/eligibility itself changed.

### `action_tasks.task_revision`
- Increment for effective changes to title (only if a writer is later introduced), due_at or status.
- Task completion, adaptive rescheduling, manual rescheduling and plan archival increment the task revision.
- Every newly inserted task starts at revision 1.
- A plan replacement that archives multiple prior tasks increments each changed row once, not once per changed field.

### Occurrence capture
- USER occurrence captures user reminder schedule revision.
- TASK occurrence captures task reminder schedule revision and task revision.
- The delivery identity includes source kind, source ID, canonical scheduled_at and the relevant captured revision tuple.
- Revision mismatch before durable RUNNING invalidates the occurrence.
- Successful finalization may advance only the exact expected source revision in the same transaction as the ExternalOperation transition and occurrence projection. A stale worker must not overwrite newer settings or task state and must not automatically resend.

## 5. Migration and startup compatibility findings

### Existing startup behavior

`main.py` calls `init_db()` and `init_commercial_db()` at application startup. `commercial_storage.init_commercial_db()` currently:
- creates `action_tasks`, `user_reminders` and `task_reminders` if absent;
- backfills missing `task_reminders` for open tasks;
- introspects `user_reminders` and `action_tasks` columns;
- adds legacy columns such as user reminder interval/timezone/daily_time and task plan metadata.

It does not currently introspect or add a revision column to `task_reminders`. The current `user_reminders` and `action_tasks` additive migration blocks are not a complete migration path for the three-counter contract.

### Migration runner status

The repository has PostgreSQL migration-ledger DDL/manifests and design documents, but the reviewed runtime tree does not contain an operational migration runner or a reminder-revision migration artifact. G309 explicitly records the absence of a dedicated runner and separates migration authoring, manual execution and read-only startup readiness. G376 confirms that the ledger DDL/manifest work did not implement the runner or apply any migration.

Therefore:
- Do not silently add revision columns through a new startup side effect as a substitute for the migration process.
- Define one additive, versioned schema transition for the three columns, with SQLite and PostgreSQL mappings and an immutable key/checksum.
- Existing rows receive deterministic baseline revision 1. This is a baseline epoch, not an attempt to reconstruct unknown historical mutation counts.
- New rows also begin at 1. A schema-level default of 1 is the smallest compatibility mechanism for existing INSERT statements that omit the new column; application writers still own every subsequent increment.
- The migration must add columns to all three tables before any worker/capability can write or read the new contract. In particular, include explicit `task_reminders` schema introspection/migration; it is missing from the current additive column inventory.
- The existing startup task-reminder backfill must be compatible with the new column and remain idempotent. It must not reset an existing revision.
- Startup readiness should verify the exact required columns/schema version and fail closed if absent or inconsistent; it must not repair or run the migration.
- PostgreSQL reminder revision parity is not currently proven by a concrete reminder capability/DDL path. The generic PostgreSQL transaction session does not itself implement these reminder/task writers. Do not claim cross-backend parity until the actual backend adapter and migration application path exist and are tested.

### Minimal baseline proposal

| Table | New column | Existing-row baseline | New-row baseline |
|---|---|---:|---:|
| `user_reminders` | `schedule_revision` | 1 | 1 |
| `task_reminders` | `schedule_revision` | 1 | 1 |
| `action_tasks` | `task_revision` | 1 | 1 |

A positive-integer constraint may be included in the migration if it is supported consistently by the chosen SQLite/PostgreSQL DDL contract. Do not add triggers or a revision-history table. Keep increments explicit in the transaction writers.

## 6. Implementation consequences

The writer migration cannot be limited to USER_DATA:

1. USER_DATA settings capability must own user reminder settings and task reminder interval recalculation.
2. USER_DATA paid-followup capability and shared scheduler must own completion, manual reschedule, adaptive rebalance and carry-forward.
3. USER_DATA diagnostic-finalization capability must update revisions during diagnostic plan replacement.
4. PAYMENT/FINALIZE settlement capability must update revisions during premium purchase plan replacement.
5. The legacy direct task-plan and settings helpers must either be migrated to the same contract or retired after compatibility closure.
6. The current reminder worker's two legacy advancement functions must be removed from the delivery path only when the occurrence + ExternalOperation worker is implemented atomically; do not partially replace one path while leaving the other state machine active.

A practical implementation order is:
- migration artifact + backend/schema contract and readiness gate;
- exact revision update helpers or direct SQL in the owning capabilities (avoid a generic framework);
- update all active writer transactions, including both newly discovered plan-replacement paths;
- tests for every writer, exact-once counters, no-op behavior, plan replacement, concurrent reschedule/complete/rebalance and stale occurrence finalization;
- then replace the worker dispatch path with the approved occurrence/ExternalOperation flow.

## 7. Required test additions

In addition to G475's matrix, add explicit cases for:
- Diagnostic finalization archives multiple existing tasks: each changed task revision increments once; each actually disabled task reminder revision increments once; all new rows start at 1.
- Premium purchase plan replacement through PAYMENT/FINALIZE UoW has the same exact counter behavior.
- Replayed diagnostic finalization or repeated premium payment settlement does not re-increment archived rows or create duplicate task/reminder rows.
- A plan replacement racing with occurrence materialization invalidates old TASK occurrences for every replaced task.
- Startup backfill after migration creates missing task reminder rows at revision 1 and leaves existing non-default revisions untouched.
- Migration from the oldest supported SQLite schema and the PostgreSQL schema baseline; exact schema/readiness mismatch fails closed.
- The legacy helper set either retains correct revision behavior or is proven unreachable and retired without breaking tests/import compatibility.

## 8. Open gates

- Approve the three-counter logical contract and the baseline value 1 for pre-existing rows.
- Decide and separately approve the additive migration artifact and exact SQLite/PostgreSQL execution path.
- Implement/approve the migration runner and read-only readiness gate before relying on versioned schema changes.
- Confirm whether legacy callable helpers are to be retained for compatibility or retired after tests/call-site closure.
- Complete the approved ExternalOperation/occurrence worker implementation before removing legacy dispatch advancement.
- PostgreSQL reminder/task adapter parity remains a separate gate.
- No DDL, migration execution, database access or runtime activation is authorized by this audit.

## 9. Non-actions

Documentation-only source audit. No application source, tests, SQL, schema, migration artifact, database, Telegram/provider configuration, deployment, merge or GitHub Actions were changed or executed. No tests, compile, lint or runtime checks were run.

Conclusion: G475's counter model is still sufficient, but two active plan-replacement writers were missing from its inventory. Both diagnostic finalization and paid-plan settlement must update the same three revision domains. The next safe decision is to approve the three-counter baseline and migration boundary; implementation remains blocked until the migration/readiness path and all writer ownership changes are approved.
