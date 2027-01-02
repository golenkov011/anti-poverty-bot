# G55 — end-to-end implementation sequence for PRODUCT callsites

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static implementation sequencing; no code, DB, tests, Actions or production changes.

## 1. Scope

G54 contains 43 PRODUCT caller/API rows and 49 direct calls. G55 groups them into complete user journeys so generation-aware implementation is not partially applied within a journey.

The product journeys share one non-negotiable prerequisite: an immutable UserDataContext captured once at scenario entry and passed through all storage operations, joins, state transitions and user-facing delivery fences. The current G12/G54 inventory does not prove that such context exists in runtime.

## 2. Shared prerequisite — P0

Before changing any journey:
1. Approve G34 and D-07 generation identity/mapping.
2. Implement/test SQLite and PostgreSQL generation repository adapters after D-08 and test permission.
3. Define immutable UserDataContext (user_id, generation_id, generation_no, consent/policy snapshot references) and fail-closed validation.
4. Add repository API signatures that require context for PRODUCT tables; no user_id-only compatibility fallback for active code.
5. Define generation-aware UoW and exact composite keys, rowcount/CAS behavior and error mapping.
6. Establish final delivery fence for data-bearing Telegram responses.
7. Provide a migration manifest and source-to-generation mapping/quarantine dry-run contract.

No user journey should switch to generation-aware writes before its complete read/write/delete/worker path is ready. This prevents a mixed mode where old code can still read or mutate rows from a different generation.

## 3. Journey J1 — diagnostic, profile, progress and financial history

**First product journey**

**G54 rows / direct calls:**
- cmd_cancel → delete_progress (1)
- cmd_financial_history → get_financial_snapshots (1)
- cmd_last_result → get_user (1)
- p_stability → finalize_diagnostic (1)
- p_stability → get_financial_snapshots (1)
- persist_progress → save_progress (1)
- start_diag → get_progress (1)
- ask_ai → get_user (1)
- successful_payment → get_user (1)

**Tables:** user_answers, diagnostic_progress, financial_snapshots.

**Implementation order:**
1. Profile/progress context-bound repository methods.
2. Diagnostic FSM captures UserDataContext once at start/resume; stale generation invalidates the flow safely.
3. Save/resume/cancel progress uses exact (user_id,generation_id) identity.
4. Finalization transaction writes profile/snapshot and clears progress under the same context/fence.
5. Snapshot history and last result filter/trim within one generation.
6. Every diagnostic/history response rechecks generation and consent immediately before delivery.
7. Legacy money migration and generation backfill remain separate, versioned steps with exact source mapping and quarantine.

**Exit evidence:** diagnostic start/resume/cancel/finalize/history/last_result and stale-flow scenarios pass on both backends; no cross-generation profile/snapshot visibility.

## 4. Journey J2 — plans, tasks, calendar, progress, history and carry-forward

**G54 rows / direct calls:**
- carry_archived_task → carry_forward_archived_task (1)
- mark_task_done → complete_task (1)
- mark_task_done → get_plan_calendar (1)
- mark_task_done → task_progress (1)
- mark_task_done → rebalance_overdue_tasks (1; G54 function-table mapping has no direct table list)
- reschedule_plan_task → reschedule_task (1)
- show_archived_plan_tasks → get_archived_open_tasks (1)
- show_plan → list_tasks (1)
- show_plan_calendar → get_plan_calendar (1)
- show_plan_calendar → rebalance_overdue_tasks (1)
- show_plan_history → get_plan_history (1)
- show_progress → get_plan_adherence (1)
- show_progress → get_repeatedly_rescheduled_tasks (1)
- show_progress → task_progress (1)
- show_task_schedule_history → get_task_schedule_history (1)
- successful_payment → add_plan_tasks (1)

**Tables:** action_plan_revisions, plan_diagnostic_links, action_tasks, task_schedule_events, task_reminders, and read-only diagnostic snapshot linkage.

**Implementation order:**
1. Approve final composite plan/task/event keys and parent-child ownership.
2. Add context-bound task list/complete/reschedule/history/calendar/progress repository methods.
3. Update all joins to include user_id + generation_id + task_id.
4. Update previous_plan_id and supersedes_task_id chains to remain inside one generation.
5. Make plan revision creation, task replacement, reminder creation and diagnostic link atomic within the same generation context.
6. Update archive/carry-forward to copy only within the same generation; new task gets a new identity and exact supersedes reference.
7. Rework named/partial unique indexes to match final composite uniqueness.
8. Fence every plan/task response before Telegram delivery.

**Exit evidence:** task completion/reschedule/rebalance/carry-forward/plan history/calendar and schedule history work in one generation only; no task/reminder/schedule-event join can cross generations.

## 5. Journey J3 — persistent expense analysis

**G54 rows / direct calls:**
- finish_expense_analysis → save_expense_breakdown (1)
- delete_saved_expense_analysis → delete_expense_breakdown (1)
- view_expense_analysis → get_expense_breakdown (1)
- reminder_worker → cleanup_expired_expense_breakdowns (1)

**Table:** expense_breakdowns.

**Implementation order:**
1. Capture UserDataContext at expense analysis flow start and keep it immutable in FSM context.
2. Every step rechecks privacy consent and paid entitlement under existing fail-closed rules.
3. Save/get/delete use (user_id,generation_id); expiry cleanup is generation-scoped and respects retention policy.
4. Final report delivery has a generation/consent fence.
5. /cancel, privacy revoke and account delete clear temporary FSM draft and stored report according to approved lifecycle policy.

**Exit evidence:** user cannot view/delete another generation's report; expiry and deletion do not touch payment evidence or AI global accounting.

## 6. Journey J4 — debt and savings wizards (temporary FSM-only data)

These wizards are agreed product functionality but currently use temporary FSM state rather than a persistent table in the G10/G12 storage map.

Required integration:
- capture immutable UserDataContext when each wizard begins and keep it in FSM context;
- bind every FSM transition to the same context;
- recheck privacy consent and subscription on each input step;
- on generation close/revoke/delete, invalidate the wizard and clear the draft;
- never persist temporary wizard data implicitly as a side effect of generation migration;
- final answer is fenced immediately before delivery;
- preserve existing financial calculations and guardrails.

No new persistent table is proposed unless an explicit product decision changes the storage requirement.

## 7. Journey J5 — reminders and worker delivery

**G54 rows / direct calls:**
- reminder_worker → get_due_reminders (1)
- reminder_worker → is_reminder_due (1)
- reminder_worker → advance_reminder (2)
- reminder_worker → get_due_task_reminders (1)
- reminder_worker → is_task_reminder_due (1)
- reminder_worker → advance_task_reminder (2)
- reminder_worker → set_reminders (4)
- reminders → get_reminder_settings (2)
- reminders → set_reminder_daily_time (1)
- reminders → set_reminder_interval_hours (1)
- reminders → set_reminder_timezone (1)
- reminders → set_reminders (1)

**Tables:** user_reminders, task_reminders, action_tasks.

**Implementation order:**
1. Close D-06 unknown-send and in-flight revoke policy; close D-10 authority/audit/delivery.
2. Queue returns immutable user_id + generation_id + occurrence ID, not user_id alone.
3. Claim a deterministic reminder occurrence with lease/fencing.
4. Recheck active generation, consent, entitlement and reminder opt-in immediately before Telegram send.
5. After send, reconcile exact occurrence; uncertain send becomes UNKNOWN and is not blindly resent.
6. Advance schedule only for the exact generation-bound occurrence.
7. On revoke/close, cancel future occurrences and reject stale workers.
8. Keep reminder preferences and task reminders within the same generation.

**Exit evidence:** no reminder from a closed generation can be sent; no duplicate send after ambiguous Telegram outcome; restart and worker races are covered.

## 8. Cross-journey ordering

Recommended sequence:
1. P0 shared context/repository/fence foundation.
2. J1 diagnostic/profile/progress/history.
3. J2 plans/tasks/calendar/history/carry-forward.
4. J3 expense analysis.
5. J4 debt/savings FSM context binding.
6. J5 reminder worker and delivery fences (D-06/D-10 dependent).
7. Cross-journey deletion/revoke/restore tests after lifecycle journal and deletion ledger are implemented.

J1 must precede J2 because plans/tasks reference diagnostic snapshots. J2 must precede J5 because task reminders reference tasks. J3 can be implemented independently after P0 but must share the same deletion/retention context. J4 has no persistent DB migration dependency but must be invalidated by lifecycle close.

## 9. Explicit exclusions from this PRODUCT sequence

- PAYMENT functions remain in the PAYMENT bounded context; no generation_id added.
- CONSENT_EVIDENCE migration waits for D-03.
- AI request/accounting remains MIXED_QUARANTINE pending D-02/D-05/D-08/D-09.
- Generation lifecycle/control-plane adapters and deletion ledger must be implemented before activating any new generation-aware worker.
- No agreed feature is removed or postponed; this is dependency order, not scope reduction.

## 10. Next step — G56

Prepare the J1/J2 repository API contract delta: enumerate proposed context-required method signatures, transaction boundaries, composite ownership predicates, UPSERT keys and delivery fences for diagnostic/profile/snapshot/plan/task journeys. Do not edit runtime source until G34/D-07 and implementation gates are approved.

## 11. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
