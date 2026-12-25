# G56 — repository API contract delta for diagnostic, plans and tasks

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: backend-neutral contract proposal only. No runtime source, DB, migration, tests or Actions changed.

## 1. Existing immutable context contract

The current pure domain model already defines frozen UserDataContext with exactly:
- user_id: positive integer;
- generation_id: UUID;
- generation_no: positive integer;
- consent_version: non-empty string;
- captured_at: timezone-aware datetime.

The context is captured once at the user-operation boundary. Repositories must validate it against the persisted generation record and fail closed if the generation is no longer ACTIVE, the version/identity differs, or the row version/fence is stale.

Do not add user-specific secrets, financial answers, prompts or raw consent text to this context. It carries identity/version metadata only.

## 2. Proposed product repository boundary

Keep lifecycle repository (generation state/operations) separate from product data repository. The product repository receives the immutable context explicitly:

```python
class ProductRepository(Protocol):
    def unit_of_work(
        self,
        context: UserDataContext,
        *,
        write: bool = False,
    ) -> AbstractContextManager["ProductUnitOfWork"]:
        ...

class ProductUnitOfWork(Protocol):
    def get_user(self) -> UserAnswers | None: ...
    def save_user(self, answers: UserAnswers) -> None: ...
    def get_progress(self) -> DiagnosticProgress | None: ...
    def save_progress(self, progress: DiagnosticProgress) -> None: ...
    def delete_progress(self) -> int: ...
    def insert_snapshot(self, snapshot: FinancialSnapshot) -> None: ...
    def list_snapshots(self, *, limit: int = 12) -> tuple[FinancialSnapshot, ...]: ...
    def create_plan_revision(self, revision: ActionPlanRevision) -> None: ...
    def create_plan_snapshot_link(self, link: PlanDiagnosticLink) -> None: ...
    def insert_tasks(self, tasks: tuple[ActionTask, ...]) -> None: ...
    def list_tasks(self, *, statuses: tuple[str, ...] = ()) -> tuple[ActionTask, ...]: ...
    def complete_task(self, task_id: str, *, completed_at: datetime) -> bool: ...
    def reschedule_task(
        self,
        task_id: str,
        *,
        expected_due_at: datetime,
        new_due_at: datetime,
        source: str,
    ) -> bool: ...
    def list_task_schedule_events(
        self, task_id: str
    ) -> tuple[TaskScheduleEvent, ...]: ...
```

This is a contract sketch, not copy-ready implementation. DTO names beyond UserDataContext must be reconciled with existing models before code is written.

No method accepts a bare user_id as the ownership authority. The UoW is already bound to one immutable context. Repositories must not resolve the "current generation" independently on each method call.

## 3. API signature delta for existing storage functions

### Core diagnostic/profile — storage.py

| Existing API | Proposed API | Required predicates |
|---|---|---|
| get_user(user_id) | get_user(context) | user_id + generation_id |
| save_user(answers) | save_user(context, answers) | UPSERT conflict key = approved profile composite key |
| complete_diagnostic(answers) | complete_diagnostic(context, answers) | profile upsert + progress delete in one UoW |
| save_progress(answers, current_step, last_message_id) | save_progress(context, answers, current_step, last_message_id) | user_id + generation_id |
| get_progress(user_id) | get_progress(context) | user_id + generation_id |
| delete_progress(user_id) | delete_progress(context) | user_id + generation_id; exact rowcount |

### Diagnostic finalization/history — commercial_storage.py

| Existing API | Proposed API | Required behavior |
|---|---|---|
| finalize_diagnostic(answers, result, task_titles, horizon_days) | finalize_diagnostic(context, answers, result, task_titles, horizon_days) | one UoW; validate exact context; persist profile/snapshot/plan/tasks/reminders/link; clear progress; idempotency within generation |
| record_financial_snapshot(user_id, answers, result) | record_financial_snapshot(context, answers, result) | generation-scoped insert and duplicate check |
| get_financial_snapshots(user_id, limit) | get_financial_snapshots(context, limit) | filter and retention within generation |

### Plans/tasks/schedule

| Existing API | Proposed API | Required predicates/behavior |
|---|---|---|
| add_plan_tasks(user_id, titles, horizon_days) | add_plan_tasks(context, titles, horizon_days) | create revision, tasks and reminder rows atomically |
| list_tasks(user_id) | list_tasks(context) | generation-scoped status/order |
| complete_task(user_id, task_id) | complete_task(context, task_id) | CAS on user_id + generation_id + task_id + expected status; disable exact reminder in same transaction |
| rebalance_overdue_tasks(user_id) | rebalance_overdue_tasks(context, now) | every task/reminder/event update fenced to same generation |
| reschedule_task(user_id, task_id, days_from_today) | reschedule_task(context, task_id, days_from_today) | CAS on expected due_at/status/schedule_locked; update reminder + append schedule event atomically |
| get_repeatedly_rescheduled_tasks(user_id, min_count, limit) | get_repeatedly_rescheduled_tasks(context, min_count, limit) | join events to tasks on user_id + generation_id + task_id |
| get_task_schedule_history(user_id, task_id) | get_task_schedule_history(context, task_id) | exact generation/task |
| get_plan_adherence(user_id, now) | get_plan_adherence(context, now) | aggregate only active generation |
| task_progress(user_id) | task_progress(context) | aggregate only active generation |
| get_plan_calendar(user_id) | get_plan_calendar(context) | generation-scoped plan/task query |
| get_plan_history(user_id, limit) | get_plan_history(context, limit) | revisions, links and snapshots share generation |
| get_archived_open_tasks(user_id, limit) | get_archived_open_tasks(context, limit) | archive scope limited to generation |
| carry_forward_archived_task(user_id, task_id, days_from_today) | carry_forward_archived_task(context, task_id, days_from_today) | verify source task in same generation; new task/reminder; unique supersedes edge |

## 4. Composite ownership predicates and conflict targets

Proposed logical key shapes from G25 remain pending D-07/G34 approval:

- user_answers: (user_id, generation_id)
- diagnostic_progress: (user_id, generation_id)
- financial_snapshots: (user_id, generation_id, snapshot_id)
- action_plan_revisions: (user_id, generation_id, plan_id)
- action_tasks: (user_id, generation_id, task_id)
- task_reminders: (user_id, generation_id, task_id)
- user_reminders: (user_id, generation_id)
- plan_diagnostic_links: composite owner reference to plan + snapshot in same generation
- task_schedule_events: composite owner reference to task in same generation

All of these are proposals. Do not execute migrations until the exact PK/FK/unique-key design is approved.

Required SQL rules:
1. SELECT/UPDATE/DELETE include context user_id and generation_id.
2. Any local key (task_id, plan_id, snapshot_id, event_id) is combined with the context ownership columns.
3. JOIN and correlated subqueries include generation_id on both parent and child.
4. ON CONFLICT targets exactly match approved composite unique keys.
5. Unique supersedes edge is scoped to the same user/generation; cross-generation carry-forward is impossible.
6. Read-only aggregation, history and retention queries must never mix generations.
7. No query may fetch generation_id from "latest row" and then silently apply it to a previously captured scenario.

## 5. Transaction boundaries

### T1 — diagnostic finalization

One write UoW:
1. acquire/validate exact active generation fence;
2. validate context identity, consent_version and persisted generation state;
3. validate saved progress is at the expected final step;
4. upsert completed profile;
5. insert diagnostic snapshot;
6. create plan revision;
7. insert tasks and reminder rows;
8. insert plan-to-snapshot link;
9. delete unfinished progress;
10. append required audit/event metadata;
11. commit atomically.

Any failure rolls back the whole transaction. Retry must be idempotent by stable operation identity and exact generation, not merely "no progress row found".

### T2 — task completion

One write UoW:
1. validate context/generation;
2. CAS exact task from open to done;
3. disable exact task reminder;
4. commit; return false if the task is no longer open or belongs elsewhere.

### T3 — task rescheduling/rebalance

One write UoW:
1. validate context/generation;
2. read expected task version/due_at;
3. CAS schedule change;
4. update exact task_reminders.next_at;
5. insert immutable task_schedule_events row;
6. commit.

A conflict or missing task rolls back all three writes.

### T4 — carry-forward

One write UoW:
1. validate context/generation;
2. verify archived source task belongs to the same generation;
3. verify no active successor already exists;
4. create new task with same generation and a fresh task_id;
5. insert exact supersedes_task_id link;
6. create its reminder row;
7. commit.

### T5 — read and delivery

Reads are scoped to one context. Before sending a data-bearing result, caller revalidates the generation and consent/delivery fence. The read transaction ending is not itself a delivery authorization.

## 6. Required secondary indexes (candidates only)

After workload validation, candidate generation-aware indexes include:
- action_tasks: (user_id, generation_id, status, due_at, created_at);
- task_schedule_events: (user_id, generation_id, task_id, created_at);
- task_reminders due scan: (enabled, next_at, user_id, generation_id, task_id);
- user_reminders due scan: (enabled, next_at, user_id, generation_id);
- financial_snapshots: (user_id, generation_id, recorded_at DESC);
- action_plan_revisions previous-plan uniqueness: (user_id, generation_id, previous_plan_id) WHERE previous_plan_id IS NOT NULL;
- action_tasks supersedes uniqueness: (user_id, generation_id, supersedes_task_id) WHERE supersedes_task_id IS NOT NULL.

These are not final index definitions. PostgreSQL/SQLite syntax, planner behavior and selectivity must be measured in isolated environments. Do not add them in production now.

## 7. API compatibility and rollout rule

- New context-required API versions must be explicit; do not silently make context optional.
- A legacy adapter may exist only for controlled test/compatibility period and must fail closed in production once generation mode is enabled.
- No mixed mode where writes are generation-scoped but reads remain user_id-only.
- Feature flags may disable a whole journey until its read/write/delete/worker/delivery path is complete; do not remove or defer product functionality permanently.
- Rollout must be journey-atomic: J1 complete before J2, J2 before task reminders; expense and FSM wizards follow P0.

## 8. Acceptance criteria (not run)

1. Every method requires UserDataContext.
2. Mismatched/closed generation rejects read/write.
3. Same user with two generations cannot read or mutate the other's rows.
4. UPSERT conflict keys and unique indexes match final composite keys.
5. Finalization rolls back all profile/snapshot/plan/task/reminder/link changes on any injected failure.
6. Task completion updates task and reminder atomically.
7. Reschedule updates task, reminder and schedule event atomically.
8. Carry-forward cannot cross generations or create duplicate successor.
9. Read/history/aggregation queries are generation-scoped.
10. Final Telegram response is fenced after read and before send.
11. SQLite/PostgreSQL contract vectors match.
12. No old user_id-only product writer remains in J1/J2 paths.

## 9. Next step — G57

Prepare the J1/J2 failure-mode and idempotency matrix: every multi-write transaction, stale context, concurrent task update, duplicate Telegram update, restart and response-send failure; specify expected persisted state and safe retry. No implementation or tests.

## 10. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
