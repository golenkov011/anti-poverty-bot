# G19 — карта интеграции диагностики, планов и платных финансовых сценариев

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: статический аудит исходников и проект миграции; runtime-код и БД не менялись.

## 1. Проверенные исходники
storage.py: get_user, save_user, complete_diagnostic, save_progress, get_progress, delete_progress.
bot.py: diagnostic FSM, persist_progress, last_result, financial_history, privacy/revoke/delete, completion and delivery.
diagnostic.py: pure diagnose(UserAnswers).
commercial_storage.py: finalize_diagnostic, snapshots, action tasks, task schedule/history, reminders, expense breakdown.
commercial.py: expense/debt/savings FSMs and plan/calendar/progress handlers.
Prior G6/G10/G12/G13 manifests and G8 migration safety specification.

## 2. Текущие user_id-only ownership gaps
Product storage APIs do not accept immutable UserDataContext:
- profile: user_answers(user_id);
- unfinished diagnostic: diagnostic_progress(user_id);
- completed snapshots: financial_snapshots(user_id);
- plans/tasks/history: action_tasks, action_plan_revisions, schedule history and task reminders by user_id;
- reminder settings/queue: user_reminders(user_id), task_reminders(user_id,task_id);
- expense report: expense_breakdowns(user_id), 30-day expiry.

Exact schema inventory remains governed by G10/G11/G8; this flow map does not replace the machine-readable source manifest.

## 3. Диагностика и профиль

Current flow:
1. Diagnostic entry checks current privacy consent, loads saved progress and places answers into FSM state.
2. Each answer updates in-memory UserAnswers and persists unfinished progress.
3. Final step calls pure diagnose, builds plan titles and calls finalize_diagnostic.
4. finalize_diagnostic validates final-step progress/profile consistency and atomically saves profile, removes progress, stores a financial snapshot, archives/replaces prior tasks and creates new tasks/reminder rows.
5. Final report and comparison are sent after storage commit.
6. last_result reconstructs a report using current diagnostic logic; it is not an immutable historical calculation.

Target:
- Capture immutable context once when the diagnostic scenario begins; persist generation identity in FSM metadata and progress.
- Every answer read/save uses exact (user_id,generation_id); never resolve a new active generation halfway through the questionnaire.
- Finalizer receives that same context and, in one UoW, verifies ACTIVE generation and consent, saves profile/snapshot/plan/tasks, clears only same-generation progress and commits.
- Retry reuses a stable diagnostic-run/operation identity so response retry cannot duplicate snapshot/plan.
- Re-diagnostic within the same consent generation creates a new plan revision/snapshot, not a new privacy generation. New consent after revoke creates a new generation only after close/deletion protocol completes.
- Snapshot should eventually store methodology/version. Until then, last_result remains recalculated with current logic and must not be presented as a frozen historical calculation.

## 4. Планы, задачи и календарь

Current flow:
- finalize_diagnostic and add_plan_tasks create plan revisions, archive prior open/done tasks and create task reminders.
- list_tasks, complete_task, reschedule_task, overdue rebalance, task history, plan calendar/history, archive and carry-forward query by user_id.
- done may complete a task, disable its reminder and rebalance other overdue tasks.
- reschedule writes schedule history and protects manually locked dates.
- Reminder worker independently reads task reminders.

Target:
- All task/plan/schedule tables need generation ownership and composite keys/FKs; user_id-only joins/deletes/UPSERTs are insufficient.
- Each handler captures one context per command and passes it through all storage calls.
- Adaptive rebalance operates only within exact generation and plan; never moves tasks in another generation.
- Every task read/write verifies user + generation + task ownership.
- Archive, carry-forward and plan revision history remain within one generation; a new generation never inherits old tasks automatically.
- Task reminder rows carry generation_id and exact task composite owner key.

## 5. Анализ расходов

Current flow:
- FSM collects up to 12 unique categories; temporary draft is in aiogram MemoryStorage.
- expenses_done calculates totals/shares and saves completed report in expense_breakdowns; it expires after 30 days.
- expenses_view reads and lazily removes expired report; expenses_delete explicitly deletes it.
- Every wizard step checks active subscription and current privacy consent, but no immutable generation is captured in FSM.

Target:
- Capture context when expenses starts; store generation ID/context fingerprint in FSM.
- Every category input and finish/cancel validates same context under lifecycle fence. A generation change/revoke invalidates the draft; never rebind it to a new generation.
- Save/view/delete/expiry cleanup are exact generation-scoped operations; expiry worker deletes only the specified generation row.
- Preserve 30-day retention and explicit delete behavior.
- Saved report payload stays out of generic operation journal/audit.

## 6. Планирование долгов и накоплений

Current flow:
- Debt wizard collects income, essential expenses, other fixed expenses, debt entries, strategy and extra payment; calculates and returns a plan.
- Savings wizard collects target, current savings, monthly contribution and optional horizon; calculates and returns scenarios.
- Drafts exist only in FSM MemoryStorage and are cleared after finish/cancel or relevant commands; neither wizard currently persists a completed detailed scenario.
- Every step checks subscription and current privacy consent; no immutable generation context is bound to the FSM draft.

Target:
- Capture immutable context once at wizard start and bind every step to it.
- Each input/finish rechecks exact context, consent and subscription under generation lifecycle fence.
- A revoked/closed generation cannot finish or display its old draft. Preserve existing draft-loss warnings on start/revoke/delete.
- Do not silently add persistent storage for debt/savings scenario data; persistence/retention is a separate product decision. If history is approved later, add explicit table, purpose, retention, deletion and consent coverage first.
- Calculation functions remain pure and must not acquire DB/provider dependencies.

## 7. Чтение и пользовательская доставка

The following read/response families need one captured context and final delivery fence:
- last_result, financial history and snapshot comparison;
- plan, calendar, plan_history, plan_archive, task_history;
- progress, adherence and repeated reschedule analysis;
- expense view and paid wizard outputs;
- task completion/reschedule confirmations and diagnostic completion report.

A generation may close after a read but before Telegram delivery. Revalidate exact context before sending data-bearing output; suppress stale results. Never fetch a fresh generation and reuse a result computed from an old one.

## 8. Порядок миграции и инварианты

1. Generation registry/operation journal and lock contracts schema-ready in isolated test DB.
2. Build exact table-to-owner composite-key migration from G10/G11; include progress, profile, snapshots, plans, tasks, schedule history, reminder settings/task reminders and expense breakdown.
3. Establish deterministic legacy mapping or quarantine per D-07; do not assign legacy records to a newly consented generation by assumption.
4. Backfill parent-first with row counts, orphan detection and quarantine ledger.
5. Add composite unique keys/FKs/indexes; preserve current data and query semantics.
6. Implement repositories/UoWs; every CRUD, UPSERT, JOIN, DELETE, worker queue and cleanup receives context.
7. Add context to FSM start metadata and reject stale steps.
8. Add final output delivery fences.
9. Shadow-read old vs generation-aware repositories; verify parity before cutover.
10. Exercise rollback and deletion-ledger restore replay before enabling workers.

No partial migration may route some user_id-only operations into a generation-aware table while other writers continue mutating the old keyspace.

## 9. Обязательные проверки
- diagnostic context captured once and unchanged across all 10 answers;
- progress from generation A cannot load/save/complete in B;
- finalization atomic across profile/progress/snapshot/plan/tasks/reminders;
- retry after commit does not duplicate snapshot or plan;
- re-diagnostic creates same-generation plan revision;
- plan/task/history/archive/carry-forward reads and writes are generation isolated;
- task IDs cannot cross generation even if known;
- automatic rebalance never crosses generation;
- expense FSM rejects generation switch/revoke at every step;
- expense save/view/delete/expiry are exact generation scoped;
- debt/savings FSM drafts cannot resume in another generation;
- final Telegram delivery fence suppresses stale report/plan/expense result;
- SQLite/PostgreSQL parity, independent connection races and rollback.

## 10. Блокеры и статус
D-03 consent evidence, D-07 legacy mapping/quarantine, D-08 test DB identity/permission and D-09 backup/restore remain owner decisions. No production code, SQL, schema, migration, test DB, Neon, Infrlo, Telegram, AI provider, secret, deployment or payment setting was changed. Runtime tests and GitHub Actions were not run.

## 11. Следующий этап
G20: consolidate G0–G19 into a dependency-ordered implementation register, identify pure work that can proceed without DB decisions, and prepare adapter contract acceptance criteria. No tests/Actions/DB until the explicit permission gate.
