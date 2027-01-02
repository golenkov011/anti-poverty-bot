# G230 — Diagnostic, Action-Plan and Task Lifecycle Static Audit

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Scope: read-only inspection of current runtime handlers and storage paths. This document does not authorize implementation.

## 1. Source baseline

The following files were fetched from the target branch during this review:

| File | Blob SHA |
|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |

This is a static source review. It does not establish live database state, runtime race behavior, PostgreSQL lock behavior, or deployment state.

## 2. Diagnostic questionnaire route

Observed in `bot.py`:

1. `start_diag` checks current privacy consent, then reads persisted diagnostic progress. If no progress exists, it creates `UserAnswers` and persists the initial `income` step before setting FSM state.
2. Each answer handler checks current privacy consent before processing the answer.
3. Numeric and yes/no answers are copied into a replacement `UserAnswers` object and persisted through `persist_progress` before advancing the in-memory FSM state.
4. `persist_progress` calls `save_progress`; only after success does the handler update FSM data/state.
5. The final stability handler calculates the result first, obtains the subscription, chooses a 30-day or 90-day plan horizon, builds tariff-specific checkpoint titles, then calls `finalize_diagnostic`.
6. If finalization raises a storage error, the handler tells the user to retry; it explicitly anticipates that the result may already have committed and relies on idempotent finalization behavior.
7. After successful finalization, the handler separately reads up to two financial snapshots to build a comparison response. A comparison read failure does not undo the saved result.

Positive controls:
- consent is checked on each questionnaire answer, not only at start;
- durable progress is saved before advancing the FSM;
- duplicate Telegram message IDs are checked against persisted progress metadata;
- calculation occurs before replacing the completed profile;
- finalization and post-finalization comparison are separate, so a comparison read failure does not imply rollback of a committed diagnostic.

## 3. Cancellation and consent boundary

Observed in `bot.py`:

- `/cancel` treats the paid expense, debt and savings wizard states separately: it clears the FSM draft and does not call `delete_progress` for the diagnostic questionnaire.
- In other states, `/cancel` calls `delete_progress` and then clears FSM state.
- The diagnostic consent check and the progress write are separate calls. The route-level check is useful, but this inspection does not establish a shared durable authorization fence that serializes a concurrent consent revoke against `save_progress` or finalization.
- The account-delete handler calls Telegram subscription cancellation (when applicable), then local subscription synchronization, then `delete_account_data`. That lifecycle is tracked separately in G228 and is not implemented here.

## 4. Action-plan and task storage

Observed in `commercial_storage.py` (the runtime import used by `bot.py`):

- `finalize_diagnostic` in `commercial_storage.py` writes the completed user record, removes diagnostic progress, inserts a financial snapshot, trims snapshot history to the latest 12, archives previous open/done tasks, disables their reminders, creates the new action tasks and task-reminder rows, writes an action-plan revision, and writes a plan-to-diagnostic link before committing.
- The separate `add_plan_tasks` path in `commercial_storage.py` also archives previous open/done tasks, disables prior reminders, creates new tasks and reminder rows, writes an action-plan revision, and commits.
- `storage.py` additionally contains a separate `complete_diagnostic` function and the `save_progress`, `get_progress` and `delete_progress` functions. The bounded runtime caller scan found the progress functions called from `bot.py`; it did not find a caller for `complete_diagnostic` in the inspected runtime modules. This function must not be conflated with the runtime `commercial_storage.finalize_diagnostic` path.
- `complete_task` changes an open task to done and disables its reminder in the same storage transaction.
- `reschedule_task` reads the current due date, conditionally updates only the matching still-open task, locks the schedule, records a schedule event, and upserts the reminder schedule.
- Adaptive overdue-task rebalance uses conditional updates and writes both reminder schedule changes and a schedule event when it moves a task.
- Task operations shown here use their own storage connections/commits. This source review does not show a common transaction manager or a shared user-authorization/lifecycle fence around these writes.

## 5. Findings and severity

| ID | Severity | Finding | Consequence / required proof |
|---|---|---|---|
| G230-F01 | HIGH | Consent checks and diagnostic progress writes are separate operations. | A revoke/write race is not excluded by the current route-level check. Needs a shared authorization-fence design and concurrency acceptance case before implementation. |
| G230-F02 | HIGH | Plan/task mutations use independently committed storage operations; no concrete shared UoW/lifecycle fence was found in the inspected path. | A close/revoke operation may not serialize with task completion, reschedule, plan rebuild or diagnostic finalization. Prove with complete writer/caller inventory and transaction integration. |
| G230-F03 | MEDIUM | Diagnostic finalization performs several related data mutations and has a retry/idempotency path. | Existing behavior is a positive control, but SQLite/PostgreSQL parity, concurrent duplicate finalization and failure injection remain to be demonstrated. |
| G230-F04 | MEDIUM | `add_plan_tasks` is a second plan-generation path separate from diagnostic finalization. | Both paths must share identical plan lifecycle invariants and be included in the eventual caller manifest. |
| G230-F05 | MEDIUM | Task completion, manual reschedule and adaptive rebalance update task/reminder/event records through their own transactions. | Their races with reminder delivery and account close are not proven safe by this static review. |
| G230-F06 | MEDIUM | Snapshot retention is count-based (latest 12), while plan/task history has no time-based retention rule established by this inspection. | Retention and deletion behavior remain subject to the G34, D-03 and O-113 legal/owner gates; do not infer a retention period. |

## 6. Required acceptance evidence

Before these flows can be marked closed, the implementation/test plan must demonstrate:

1. A consent revoke committed before a diagnostic progress write prevents that write; a write authorized first has a deterministic and documented outcome.
2. Account-close fencing prevents subsequent progress, snapshot, plan, task, reschedule and reminder mutations.
3. Diagnostic finalization is atomic across profile, progress, snapshot, task archive/create, reminder disable/create, plan revision and diagnostic link.
4. Repeating the final answer after an uncertain client response does not create duplicate snapshots, plans or tasks.
5. Concurrent diagnostic finalization and plan rebuild have a deterministic winner and preserve one valid active plan.
6. Task completion racing with reminder claim/send cannot re-enable or deliver a reminder for a completed task.
7. Manual reschedule racing with adaptive rebalance preserves the user's locked date and produces consistent reminder/event records.
8. SQLite and PostgreSQL behavior matches under rollback, uniqueness and two-session concurrency tests.
9. Revoke and account deletion remove or retain every diagnostic/plan/task record according to an approved data-retention matrix.

## 7. Implementation boundary

This audit is documentation-only. It does not authorize:
- edits to `bot.py`, `storage.py`, `commercial_storage.py`, tests or runtime configuration;
- schema/DDL/migration or database/Neon operations;
- compilation, local test execution or GitHub Actions;
- Telegram/provider API calls;
- production, deployment, merge or PR workflow changes.

## 8. Next work

G231 should close the exact diagnostic/plan/task writer and caller inventory against the current branch, then reconcile every writer with the UserAuthorizationFence and G34 close protocol. Any source patch must be a separate, narrowly scoped owner approval after the missing G34 and legal decisions are resolved.
