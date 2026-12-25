# G265 — Task, Plan and Reminder Writer-to-Dispatcher Ownership Map

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Reviewed commit: 91df68bef0feda8d63725a2131bb68ac7532fcd1
Type: bounded read-only source/callsite inventory; no implementation authorization.

## 1. Purpose and scope

G265 continues WP-00 by mapping the runtime task/plan/reminder handlers to their storage writers and worker dispatch path. It uses exact branch source files and literal symbol references in the root runtime/contract modules. This is not a full AST call graph, not a live database check and not a concurrency proof.

## 2. Source baseline

- commercial.py: 7b5fdc0f84917926f5acb73321ba3a35fba60907
- commercial_storage.py: 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17
- bot.py: e1e035661546697cdfb589c70104fbf21d64ebe9
- main.py: 64856fc238d3542f00304d78e63886ea6d90741c
- product_repository.py: e920f15e05565db017fa421f4a31a6594662b4b2
- reminder_repository.py: f32e4bdf562262ff705390bd94c5e53ce21717ab
- transaction_uow.py: 17bc1a32b33e597d9d50897866a68a82e83bed50

## 3. Runtime writer map

| User/runtime operation | Handler/caller | Storage writer(s) | Current local transaction boundary |
|---|---|---|---|
| Complete diagnostic | bot.py final diagnostic handler | commercial_storage.finalize_diagnostic | One commercial_storage transaction covers profile/snapshot/task replacement/reminder changes/plan revision/link, as documented in G230/G236 |
| Create/rebuild plan | commercial.py plan generation | commercial_storage.add_plan_tasks | One storage transaction for task archive/replacement and reminder rows |
| Complete task | commercial.py command handler | commercial_storage.complete_task; then rebalance_overdue_tasks when appropriate | Task status and reminder disable are committed together; rebalance has its own caller path/transaction semantics to preserve |
| Reschedule task | commercial.py command handler | commercial_storage.reschedule_task | Task due date, schedule event and reminder timing update together |
| Rebalance overdue tasks | calendar and task-completion handlers | commercial_storage.rebalance_overdue_tasks | Storage-owned transaction; must be checked for composition before future UoW integration |
| Carry forward archived task | commercial.py command handler | commercial_storage.carry_forward_archived_task | Successor task and task_reminders row inserted together; source-defined partial unique index on supersedes_task_id |
| Toggle reminders | commercial.py command | commercial_storage.set_reminders | Parent user_reminders enabled flag is updated in its own transaction |
| Change reminder interval | commercial.py settings command | commercial_storage.set_reminder_interval_hours | Storage-owned settings transaction; recomputes eligible task reminder next_at values |
| Change reminder timezone | commercial.py settings command | commercial_storage.set_reminder_timezone | Storage-owned settings transaction; recalculates ordinary reminder timing |
| Change reminder daily time | commercial.py settings command | commercial_storage.set_reminder_daily_time | Storage-owned settings transaction; recalculates ordinary reminder timing |

## 4. Reminder worker dispatch path

The worker is defined in commercial.py::reminder_worker. main.py::run_workers starts reminder_worker(bot) as a separate asyncio task from polling. The reviewed source shows these storage interactions:

1. Fetch due ordinary reminders with get_due_reminders.
2. Recheck ordinary eligibility with is_reminder_due.
3. Send Telegram message.
4. Advance ordinary schedule with advance_reminder.
5. Fetch due task reminders with get_due_task_reminders.
6. Recheck task eligibility with is_task_reminder_due.
7. Send Telegram task reminder.
8. Advance task schedule with advance_task_reminder.

The legacy worker has no durable per-occurrence claim, no shared UserAuthorizationFence transaction, no durable ExternalOperation RUNNING marker and no provider receipt/UNKNOWN reconciliation path in the reviewed runtime. Exceptions may advance/suppress schedule state as detailed in G233/G238; this document does not repeat those findings as new runtime observations.

## 5. Contract modules are not runtime adapters

product_repository.py exposes product/task repository Protocol methods for diagnostic finalization, task completion, reschedule, rebalance and carry-forward. reminder_repository.py exposes pure queue/lease/receipt/gateway Protocols. The bounded runtime scan did not find these Protocols wired into the commercial.py handlers or main.py worker. transaction_uow.py remains a capability contract rather than a concrete shared operational transaction manager.

Therefore, do not infer that the presence of ReminderOccurrence, ReminderQueueRepository or ProductRepository Protocols means the production worker already uses them.

## 6. Preserved local atomicity and cross-context gaps

Preserve these existing local units while introducing the fence:
- diagnostic finalization as one product transaction;
- task completion plus reminder disable;
- task reschedule plus schedule event plus reminder timing;
- carry-forward successor plus task_reminders insertion;
- reminder setting mutation and its associated schedule recalculation.

They still lack the common first serialization point needed to order them against revoke/close and a concurrent reminder dispatch. The final eligibility read and Telegram send are not atomic with task completion, reschedule, opt-out, consent revoke or account close. advance_task_reminder also needs exact occurrence/schedule revision CAS so an old worker cannot overwrite a newer schedule.

## 7. Required target transaction phases

For a reminder occurrence, the target contract remains:
- prepare stable occurrence identity and revision;
- atomically acquire UserAuthorizationFence first, validate consent/entitlement/opt-in/task state and revision, claim the canonical lease and commit ExternalOperation RUNNING;
- close the transaction before Telegram I/O;
- persist delivered/definitive failure/UNKNOWN evidence in a new transaction;
- update schedule only with exact occurrence and revision CAS;
- never blindly retry an ambiguous Telegram outcome.

For task mutation, acquire the same user fence first and atomically update the task revision plus invalidate/revise affected pending occurrences. The existing local task/reminder transaction should be extended, not split into weaker commits.

## 8. Findings

- G265-F01 HIGH: current handlers still call legacy commercial_storage writers directly; fence/UoW Protocols are not runtime-wired.
- G265-F02 HIGH: reminder worker remains read-check-send-advance with no durable occurrence/provider state.
- G265-F03 HIGH: task mutations and reminder dispatch can race between final eligibility read and Telegram send.
- G265-F04 HIGH: schedule advancement must be guarded by exact occurrence/revision CAS to prevent stale worker overwrite.
- G265-F05 MEDIUM: repository Protocol presence must not be mistaken for concrete adapter or runtime adoption.
- G265-F06 MEDIUM: local task/reminder atomic units are positive controls and must be preserved during migration.

## 9. Remaining proof obligations

- Full repository AST/callsite validation against this exact commit.
- Exact source-to-test mapping for each worker and task mutation path.
- SQLite rollback and PostgreSQL two-session race evidence.
- Two-worker occurrence claim and process-crash recovery.
- Fence-vs-task-completion/reschedule/opt-out/revoke/close race evidence.
- Runtime topology proof for single canonical dispatcher during cutover.

## 10. Permission boundary and non-actions

G265 is documentation-only:
- no source or test files changed or authored;
- no AST validator, compile or tests executed;
- no manifest/G54/G132 regeneration;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API calls;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

G34-O1..O5, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, O-113-01..10, R241-D01..D07 and detailed O203-06 remain open. No new implementation permission is created by this document.
