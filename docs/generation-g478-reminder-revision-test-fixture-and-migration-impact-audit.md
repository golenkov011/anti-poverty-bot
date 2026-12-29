# G478 — Reminder revision test-fixture and migration compatibility impact audit

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline: G477, commit b80f8d9c8f3859ad104562d466539843e26ad386
Scope: read-only audit of existing test suites and fixture schema compatibility for the proposed three source-revision columns. No implementation permission inferred.

## 1. Executive result

The current test suite does not yet model any of the three proposed revision columns. Eight directly relevant test modules contain 243 test functions in total; none of those modules currently references `schedule_revision` or `task_revision`.

This is a concrete implementation risk: many tests create minimal SQLite schemas by hand rather than running the production initializer or a migration. If the application capability SQL begins reading/writing revision columns before fixtures are updated, tests will fail with missing-column errors. If migration DDL uses NOT NULL columns without a default, legacy fixture INSERT statements that omit the new fields will fail.

The G477 recommendation of baseline/default 1 is therefore not merely convenient. It provides the least disruptive compatibility contract for existing INSERT statements, while tests are still required to assert exact revision behavior and the migration path.

## 2. Test-suite inventory

The following directly relevant modules were read from the G477 baseline commit.

| Test module | Test functions | CREATE TABLE occurrences | INSERT occurrences | Revision fields present |
|---|---:|---:|---:|---|
| `tests/test_reminder_settings_uow.py` | 11 | 3 | 6 | No |
| `tests/test_paid_followup_mutations.py` | 5 | 2 | 3 | No |
| `tests/test_paid_followup_uow.py` | 26 | 7 | 9 | No |
| `tests/test_paid_task_carry_forward_uow.py` | 5 | 2 | 3 | No |
| `tests/test_premium_plan_settlement_capability.py` | 5 | 2 | 3 | No |
| `tests/test_diagnostic_progress_uow.py` | 32 | 2 | 6 | No |
| `tests/test_commercial_storage.py` | 155 | 2 | 12 | No |
| `tests/test_startup.py` | 4 | 0 | 0 | No |
| **Total** | **243** | **22** | **48** | **No** |

Counts are a static inventory of test function definitions and matching SQL statement occurrences in these eight files; they are not test execution results. Parametrized cases may execute more than one test case per function.

## 3. Fixture compatibility findings

### 3.1 Hand-built UoW schemas

The focused tests for reminder settings, paid follow-up mutations, task carry-forward, premium plan settlement and diagnostic progress construct their own small SQLite schemas. They generally declare the three source tables with only the fields needed by the tested capability.

Implications:
- `tests/test_reminder_settings_uow.py` defines `user_reminders`, `action_tasks` and `task_reminders` without revision columns.
- `tests/test_paid_followup_mutations.py` and `tests/test_paid_followup_uow.py` define task/reminder tables without revision columns.
- `tests/test_paid_task_carry_forward_uow.py` and `tests/test_diagnostic_progress_uow.py` also use compact task/reminder fixtures.
- `tests/test_premium_plan_settlement_capability.py` builds a separate PAYMENT/FINALIZE fixture and must model both archived source rows and inserted rows with the revision contract.

Do not solve this by forcing every focused test to call the full production initializer. That would blur unit boundaries and could make unrelated tests depend on startup behavior. Update each minimal fixture explicitly when its capability begins to require the revision fields.

### 3.2 Commercial storage and startup tests

`tests/test_commercial_storage.py` is a large legacy storage suite with 155 test functions and its own table setup. It must be checked for:
- old INSERT statements that omit new revision columns;
- tests of legacy setter/advance helpers;
- startup schema/backfill assertions;
- plan replacement, task completion, reschedule and carry-forward expectations.

A default of 1 can preserve old INSERT statements during transition, but it does not prove that retained mutation helpers increment revisions. Those tests need explicit counter assertions or must be retired only after compatibility review.

`tests/test_startup.py` has four startup tests and no direct CREATE TABLE/INSERT statements detected by the simple scan. It still needs explicit read-only readiness expectations once a versioned migration and schema readiness contract are approved.

## 4. Required new test cases

### User reminder schedule revision
- Insert a new settings row: revision is 1.
- Effective enable/disable, interval, timezone and daily-time changes increment exactly once.
- A combined effective update increments once, not once per field.
- Repeating the same settings is a no-op and does not increment.
- Opt-out remains possible after paid access/consent is unavailable under the existing approved policy.
- Interval recalculation increments only task reminder rows whose next_at actually changes.

### Task reminder schedule revision
- New task reminder row starts at 1.
- Completion/archival increments only when enabled changes from true to false.
- Reschedule and adaptive rebalance increment exactly once per successful source-row update.
- Interval update increments each affected reminder row exactly once.
- A no-op/replayed update does not increment.
- Confirmed successful delivery updates last_sent_at + next_at and revision atomically; failed/ambiguous delivery does not advance source schedule.

### Task revision
- New action task starts at 1.
- Completion and archive state changes increment once per changed row.
- Manual and adaptive due-date changes increment once per successful CAS update.
- Plan replacement archives every changed old task once; new tasks start at 1.
- Diagnostic finalization and paid Premium settlement both obey the same rules.
- A stale task occurrence is rejected after task revision changes.

### Migration/readiness
- Migrate the oldest supported SQLite schema and preserve all existing task/reminder values.
- Existing rows receive revision 1 exactly once.
- New rows receive default 1 when legacy INSERT omits the column.
- Re-running the migration is idempotent and does not reset a non-default revision.
- Existing startup task-reminder backfill inserts revision 1 and does not overwrite existing rows.
- Readiness is read-only and fails closed on missing/wrong schema; startup does not silently apply DDL.
- Migration failure/partial application follows the existing approved migration ledger and recovery contract.
- PostgreSQL parity is a separate suite and cannot be inferred from SQLite fixture success.

## 5. Migration/default compatibility recommendation

For the proposed three columns:
- use a positive integer type with NOT NULL and default 1 where supported by both selected dialect contracts;
- backfill existing rows to 1 as part of the versioned migration;
- retain application-owned explicit increments after the baseline;
- do not use triggers;
- do not let startup initializer add the columns or rewrite revisions;
- ensure INSERT paths that intentionally create new source rows either specify 1 explicitly or safely inherit the schema default;
- test that conflict/upsert paths do not reset existing revisions to 1.

Important: the default is a compatibility baseline for omitted INSERT fields, not permission to omit revision semantics from active writer code. An UPDATE that changes a schedule/task must explicitly increment its counter in the same transaction.

## 6. Implementation sequencing implications

After O477 decisions and separate source/test permission:

1. Add migration/readiness tests and fixture contract tests first (TDD RED).
2. Add/update the versioned migration artifact only under its separate DDL authorization.
3. Update the minimal SQLite fixtures in the affected UoW suites; keep each fixture narrowly scoped.
4. Implement writer increments in the owning USER_DATA and PAYMENT capabilities.
5. Add exact counter assertions for all active and retained legacy writer paths.
6. Only then change reminder occurrence materialization/finalization to capture and compare revisions.
7. Keep the existing worker unchanged until the new occurrence/ExternalOperation flow is complete.

No tests were run in this audit. Test counts are source inventory, not pass/fail evidence.

## 7. Permission boundary and non-actions

This is documentation-only. It does not approve:
- editing tests or application source;
- adding or changing SQL/DDL/migrations;
- running any migration or database operation;
- changing startup behavior;
- running GitHub Actions;
- changing Telegram/provider configuration, deployment or production worker behavior.

No application source, tests, SQL, schema, migration artifact, database, Telegram/provider configuration, Actions, merge or deployment was changed or executed.

Conclusion: the three-counter design is compatible with the current test architecture, but only if fixture schemas and legacy INSERT assumptions are deliberately migrated. Default 1 avoids accidental INSERT breakage; explicit test assertions are still necessary to prove correct version advancement.
