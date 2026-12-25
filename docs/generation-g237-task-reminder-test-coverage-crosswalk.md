# G237 — Task and Reminder Test Coverage Crosswalk

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Type: read-only test inventory and acceptance crosswalk.

## Exact files reviewed

- `tests/test_commercial_storage.py`: `a79620fcdc5f456ae84ecab0b6ab106d29da63e7`
- `tests/test_postgres_integration.py`: `a5f09c7499cfe40c19d5d898bd32f70011e9590d`
- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17`
- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `main.py`: `64856fc238d3542f00304d78e63886ea6d90741c`

This is a bounded inventory of the two test modules above and the corresponding runtime code. It is not a repository-wide proof that no other test file exists.

## Coverage status legend

- **AUTHORED** — a matching test function exists in the inspected source file.
- **PARTIAL** — a related behavior is covered, but one or more important acceptance dimensions are not.
- **MISSING IN REVIEWED TESTS** — no direct test was found in the two inspected modules.
- **NOT EXECUTED HERE** — this inventory did not run any test. Presence of a test is not a pass result.

## SQLite / local storage coverage

| Acceptance area | Existing test(s) and location | Assessment |
|---|---|---|
| Tasks and completion baseline | `test_action_plan_and_progress` (around line 1317) | AUTHORED; basic create/complete and idempotent second completion |
| Reminder opt-in default / enable / disable | `test_reminders_are_disabled_by_default_and_can_be_enabled` (1347) | AUTHORED; basic user-level gate |
| Plan rebuild preserves completed history | `test_plan_calendar_and_history_preserve_completed_tasks_when_replanning` (2420); `test_plan_revision_records_previous_open_done_and_new_task_counts` (2491); `test_plan_history_keeps_distinct_generations_with_identical_created_at` (2515) | AUTHORED |
| Carry-forward archived task | `test_user_confirmed_archived_task_carry_forward_preserves_archive_and_locks_new_date` (2445) | AUTHORED; validates successor, source archive, locked date, duplicate repeat |
| Manual reschedule only affects open task | `test_plan_task_rescheduling_updates_only_open_task` (2543) | AUTHORED |
| Task reminder due/re-check/advance/reschedule/complete | `test_task_reminders_follow_due_date_reschedule_and_completion` (2563) | AUTHORED; combines user opt-out/re-enable and task lifecycle |
| Task reminder backfill and privacy erasure | `test_task_reminders_backfill_and_privacy_erasure` (2622) | AUTHORED; initializer backfill and revoke deletion |
| Diagnostic finalization, idempotency, rollback | `test_finalize_diagnostic_commits_profile_snapshot_and_tasks_once` (2716); `test_finalize_diagnostic_rolls_back_profile_progress_snapshot_and_tasks_on_failure` (2792); additional invalid/stale/corrupt progress cases (2751–2920) | AUTHORED; good transaction boundary coverage |
| Repeated diagnostic / plan replacement | `test_repeated_diagnostic_archives_old_plan_and_keeps_completion_history` (2661); `test_second_completed_diagnostic_replaces_open_plan_without_mixing_runs` (2968) | AUTHORED |
| Interval and repeat schedule | `test_reminder_interval_is_persistent_and_controls_daily_and_task_repeats` (3259); `test_daily_reminder_advance_uses_configured_interval` (3293) | AUTHORED |
| Legacy reminder settings migration | `test_legacy_user_reminders_schema_gets_default_interval_migration` (3310) | AUTHORED for SQLite legacy columns/defaults |
| IANA timezone and daily time | `test_reminder_schedule_uses_selected_iana_timezone_and_local_time` (3361); `test_daily_reminder_schedule_normalizes_nonexistent_dst_local_time` (3382) | AUTHORED |
| Invalid replacement plan preserves old plan | `test_invalid_replacement_plan_does_not_archive_existing_tasks` (3395) | AUTHORED |
| Adaptive overdue calendar and manual locks | `test_adaptive_calendar_moves_overdue_actions_but_preserves_milestones_and_manual_dates` (around 3462); `test_adaptive_calendar_does_not_stack_multiple_overdue_tasks_before_locked_date` (3520) | AUTHORED |
| Task schedule history and repeated reschedules | `test_task_schedule_history_records_repeated_manual_reschedules` (3610); owner scoping (3634); repeated active tasks (3644) | AUTHORED |
| Account deletion and privacy revoke atomicity | `test_account_deletion_is_atomic_and_retains_payment_ledger` (1728); rollback (1771); privacy revoke rollback (322); retained payment/subscription audit (3722) | AUTHORED |

## PostgreSQL integration coverage

| Acceptance area | Existing test(s) and location | Assessment |
|---|---|---|
| Diagnostic finalization atomicity / idempotency | `test_postgres_diagnostic_finalization_is_atomic_and_idempotent` (1813); repeated diagnostic (2025) | AUTHORED |
| Plan rebuild and completed history | `test_postgres_plan_calendar_and_history_preserve_completed_tasks_when_replanning` (2108); plan revision (2180); identical timestamps (2206) | AUTHORED |
| Carry-forward | `test_postgres_user_confirmed_archived_task_carry_forward` (2136) | AUTHORED; no two-session race test found in reviewed module |
| Manual task reschedule | `test_postgres_plan_task_rescheduling_updates_only_open_task` (2235) | AUTHORED |
| Task reminder lifecycle | `test_postgres_task_reminders_follow_due_date_reschedule_and_completion` (2255) | AUTHORED |
| User reminder enable/due/re-check/advance/disable | `test_postgres_reminder_enable_due_recheck_advance_and_disable` (2295) | AUTHORED |
| Interval / repeat | `test_postgres_reminder_interval_is_persistent_and_controls_repeat` (2400) | AUTHORED |
| Timezone / local time | `test_postgres_reminder_schedule_uses_selected_timezone_and_local_time` (2442) | AUTHORED |
| Invalid replacement plan | `test_postgres_invalid_replacement_plan_preserves_active_tasks` (2461) | AUTHORED |
| Exact 90-day plan checkpoints | `test_postgres_finalize_keeps_all_tasks_and_exact_90_day_checkpoints` (2477) | AUTHORED |
| Account deletion retains payment audit | `test_postgres_account_deletion_retains_payment_audit_records` (2569) | AUTHORED |

## Missing or partial coverage against G236/G233 acceptance

### G237-GAP-01 — HIGH: worker-to-Telegram delivery lifecycle

In the two inspected test modules no direct test was found for `commercial.py::reminder_worker()` as an async worker. The current worker:
- fetches due users/tasks;
- checks privacy consent and active subscription;
- re-checks due state;
- calls `bot.send_message()`;
- advances the schedule after success;
- on an exception after a send attempt, advances to avoid tight duplicate retries.

No inspected test directly injects Telegram success, definitive rejection, timeout-after-acceptance, process interruption, or a storage failure after successful send. Therefore worker delivery semantics are not test-proven by the reviewed suite.

### G237-GAP-02 — HIGH: consent/disable/close race after final check

Storage tests validate the due predicate and opt-out behavior when calls are sequential. They do not prove that a concurrent revoke, reminder disable, subscription expiry or account-close fence occurring after the last check but before `send_message()` prevents the send. There is no shared durable authorization fence in the reviewed worker path.

### G237-GAP-03 — HIGH: ambiguous send and crash recovery

No inspected test proves durable distinction between:
- provider call not started;
- provider call started and definitely rejected;
- provider accepted but response timed out;
- send succeeded but schedule advancement failed.

The current task worker's `delivery_attempted` marker is in memory only. Restart recovery and duplicate suppression are not proven.

### G237-GAP-04 — HIGH: concurrent due workers / occurrence claim

No inspected test runs two workers or two PostgreSQL sessions against the same due reminder occurrence. No durable occurrence lease, fencing token or unique delivery receipt is tested. The single-process comment on the worker is not a database-level single-worker guarantee.

### G237-GAP-05 — MEDIUM: carry-forward two-session race and orphan prevention

SQLite/PostgreSQL sequential tests prove ordinary carry-forward behavior and repeat refusal. They do not prove two concurrent requests yield exactly one successor, nor that the losing request leaves no reminder row. The partial unique index is source-defined; live index application and two-session behavior remain unverified.

### G237-GAP-06 — MEDIUM: startup backfill and opt-in semantics

SQLite test verifies a missing task reminder is backfilled and privacy revoke erases it. No matching PostgreSQL backfill test was found in the reviewed module. No explicit test settles whether a user opting in after a long opt-out should receive an already-overdue task reminder immediately or have it shifted forward.

### G237-GAP-07 — MEDIUM: task/user relation integrity

No reviewed test injects an orphan task reminder, mismatched user_id/task_id pair, task deletion with reminder remaining, or a live foreign-key/index catalog mismatch. Application queries join by task and user; database enforcement remains unverified.

### G237-GAP-08 — LOW / PRODUCT ACCEPTANCE: schedule semantics

Existing tests cover interval, IANA timezone, local daily time and one DST nonexistent-time normalization case. More edge cases remain: ambiguous repeated local time at DST fall-back, changing timezone while a task reminder is already due, and opt-out followed by opt-in with overdue rows.

## Existing coverage is not execution evidence

The test functions listed above were found by reading the current branch files. This G237 task did not execute them. The previously authorized local run of seven P0 ExternalOperation test modules does not include these two test modules and does not establish that reminder/task tests pass. No GitHub Actions were run.

The PostgreSQL tests are source-authored integration tests; their presence does not prove that the configured isolated test database was reachable or that these tests passed.

## Recommended acceptance suite order (no test authoring or execution performed)

1. Preserve and run existing SQLite task/reminder tests after explicit test-run approval.
2. Run the existing PostgreSQL task/reminder subset against the isolated test branch only after separate DB/test approval and identity verification.
3. Add a dedicated async worker test harness for success, definitive rejection, ambiguous timeout, send-success/advance-failure, and process restart.
4. Add authorization race tests for revoke, reminder off, subscription expiry, task completion/reschedule and account close between due read, final authorization and provider invocation.
5. Add two-session carry-forward and due-occurrence claim tests on both SQLite and PostgreSQL.
6. Add failure injection for reminder-row insert/backfill and transaction rollback.
7. Record each result separately: source-authored, executed, passed, SQLite verified, PostgreSQL verified, concurrency verified, live provider behavior verified. Do not collapse these into one generic "tested" status.

## Release gate summary

- Task and plan persistence: substantial authored SQLite and PostgreSQL coverage.
- Reminder schedule persistence/settings: substantial authored SQLite and PostgreSQL coverage.
- Reminder worker/provider delivery: NOT PROVEN by the two reviewed test modules.
- Authorization races and account-close serialization: NOT PROVEN.
- Multi-worker concurrency and durable UNKNOWN recovery: NOT PROVEN.
- Live schema/index/constraint parity: NOT PROVEN.
- No tests, compile, GitHub Actions, database/Neon, Telegram/provider API, production, deployment, merge or PR workflow operation was performed in G237.
- No source/test/schema change is authorized by this documentation crosswalk.

## Next safe step

Continue static review by mapping each uncovered worker/delivery invariant to exact production callsites and the G233/G201/G203/G34 contracts. Any new test authoring, test execution, schema work or runtime verification requires the applicable separate approval.
