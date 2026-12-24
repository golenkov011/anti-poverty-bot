# G232 — Archived Task Carry-Forward Integrity Review

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Scope: read-only static review of `/plan_archive`, `/carry_task`, and the corresponding persistence function.

## Source baseline

- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`

## Observed flow

1. `/plan_archive` calls `get_archived_open_tasks(user_id, limit=30)` and presents eligible unfinished archived tasks.
2. `/carry_task` validates the task ID and day count in the handler, then calls `carry_forward_archived_task(user_id, task_id, days_from_today)`.
3. The storage function independently validates days (1–30) and a 32-character hexadecimal task ID.
4. It verifies that the source task belongs to the user and has status `archived`.
5. It locates the active plan using the latest task in `open` or `done` state.
6. It rejects a task when an open/done task in the active plan has the same normalized title.
7. It inserts a new open task in the active plan, with `schedule_locked=1` and `supersedes_task_id` pointing to the archived source task.
8. It inserts the corresponding enabled `task_reminders` row and commits both inserts in the same connection/transaction.
9. `get_archived_open_tasks` excludes archived rows for which a carried task already references the source through `supersedes_task_id`.

## Positive controls

- Ownership and archived status are checked before copying.
- The storage function repeats validation rather than trusting handler-only checks.
- New task and reminder rows are committed together.
- Carried tasks are schedule-locked, so adaptive rebalance should not move the user-selected date.
- The archived source remains archived; carry-forward creates a linked new task rather than mutating the old history.
- Duplicate active task titles are rejected.
- The archive query hides a source task once a carried successor exists.

## Remaining proof obligations

| ID | Priority | Gap / question | Required evidence |
|---|---|---|---|
| G232-F01 | HIGH | Concurrent duplicate `/carry_task` requests must be shown to produce at most one successor for a source task. | Verify actual unique index/constraint for `supersedes_task_id` in the current schema and run two-session SQLite/PostgreSQL race tests. |
| G232-F02 | HIGH | Carry-forward does not visibly acquire the proposed common user authorization fence. | Prove that account close/revoke cannot race with insertion of the successor and reminder. |
| G232-F03 | MEDIUM | The active plan is inferred from the latest open/done task, not selected by a dedicated active-plan state record in this function. | Prove behavior for empty, concurrently rebuilt, or partially archived plans. |
| G232-F04 | MEDIUM | Duplicate detection is based on normalized title within the active plan. | Confirm this is the intended product rule and test near-simultaneous copies with different source tasks but equal titles. |
| G232-F05 | MEDIUM | The route/storage function has no durable user-facing operation receipt. | Confirm that retry after uncertain Telegram response returns a stable outcome and does not create a second successor. |
| G232-F06 | MEDIUM | Carry-forward creates a reminder row immediately; reminder eligibility/delivery is handled by a separate worker. | Include the new row in reminder lease/fencing, consent and subscription re-check, and account-close tests. |

## Important nuance

The static review confirms one transaction for the new task and its reminder row in this function. It does **not** prove concurrency safety by itself: that depends on the deployed schema constraints, transaction isolation, and a real two-session test. The review did not inspect the live database catalog.

## Next steps

- Include `carry_forward_archived_task` in the full AST caller manifest.
- Inspect source DDL and all migration definitions for a unique constraint/index on `supersedes_task_id`.
- Add exact race and retry acceptance cases to the eventual test matrix, after separate test-authoring/execution approvals.
- Integrate carry-forward with the approved UserAuthorizationFence/G34 close protocol before production use of the new architecture.

## Non-actions

No source/test/schema edits, compile, local tests, Actions, DB/Neon access, Telegram/provider API calls, production changes, deployment, merge or PR workflow changes.
