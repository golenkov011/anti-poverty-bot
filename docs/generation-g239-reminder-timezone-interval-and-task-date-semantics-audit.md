# G239 — Reminder Timezone, Interval and Task-Date Semantics Audit

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Type: read-only static source, test and product-semantics audit.

## Exact source baseline

- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17`
- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `tests/test_commercial_storage.py`: `a79620fcdc5f456ae84ecab0b6ab106d29da63e7`
- `tests/test_postgres_integration.py`: `a5f09c7499cfe40c19d5d898bd32f70011e9590d`

## Scope

Review the exact behavior of reminder timezone, daily local time, repeat interval, opt-out/re-enable, task due date and DST handling. Compare the SQLite/PostgreSQL test cases and identify semantics that need explicit acceptance before changing code.

No tests, compile, database, Telegram or production operation was performed.

## Current behavior confirmed in source

### 1. Ordinary daily overview reminder

- Settings are stored in `user_reminders.interval_hours`, `timezone_name`, `daily_time`, `enabled`, `next_at`.
- Supported intervals are 24, 48, 72 and 168 hours.
- `_next_daily_reminder_at()` converts `now` into the selected IANA timezone, chooses the configured wall-clock time, and if today's time has passed, advances the local calendar date by `interval_hours // 24` days.
- The result is stored as UTC.
- Thus ordinary overview reminders preserve the selected local wall-clock time across timezone/DST changes; the elapsed UTC duration may be 23/25 hours around DST boundaries for a nominal 24-hour cadence, and can similarly vary for larger day multiples.
- Changing timezone or daily time while reminders are enabled recomputes the ordinary `next_at`. When disabled, the settings upsert deliberately preserves the previous `next_at`; enabling later recomputes it using the current settings.
- `set_reminders(False)` disables the parent reminder and sets its own next_at to now plus the interval. `set_reminders(True)` re-enables it and recalculates the ordinary next_at.

### 2. Task reminder first delivery

- Plan creation stores `due_at = now + timedelta(days=due_days)` as an ISO timestamp; `task_reminders.next_at` is initialized to that same timestamp.
- The initial task reminder is therefore tied to the task's due timestamp, not to the configured daily overview wall-clock time.
- The user's timezone and daily_time settings do not rewrite existing task due_at/first task reminder timestamps.
- Manual reschedule writes a new task due_at and matching task_reminders.next_at in one storage transaction, resets last_sent_at, and locks the task schedule.

### 3. Task reminder repeats after the first delivery

- `advance_task_reminder()` calculates the next occurrence as `now + timedelta(hours=interval_hours)`.
- This is an elapsed-duration calculation, unlike ordinary daily reminders, which use local calendar days and a configured wall-clock time.
- A task reminder repeated every 24 hours may therefore shift its local wall-clock time after a DST transition, while the ordinary overview reminder retains its selected local time.

### 4. Changing the repeat interval

- `set_reminder_interval_hours()` updates the parent interval.
- For open tasks that have a non-null `last_sent_at`, it recalculates task reminder next_at as `last_sent_at + new interval`.
- For task reminders that have never been sent (`last_sent_at IS NULL`), this function does not move their initial next_at; the first occurrence remains anchored to due_at.
- The function performs these updates in one database transaction.
- If the recalculated next_at is already in the past, the row can become due immediately; there is no explicit grace period in this function.

### 5. Task reminder display date

- The worker parses the `due_at` string from the due-list query and formats it directly as `%d.%m.%Y`.
- It does not convert that timestamp to the user's `timezone_name` before formatting.
- Plan creation stores `due_at` as the UTC ISO timestamp returned by `_iso(now + timedelta(days=...))`.
- Consequently, the date displayed in a task reminder is the date component of the stored timestamp, not a date explicitly localized for the user. For users whose local date differs from UTC near midnight, the displayed calendar date may differ from their local date.
- This is a user-facing consistency question, not proof that the underlying due timestamp is wrong.

### 6. Global opt-out and later opt-in

- `set_reminders(False)` changes the parent `user_reminders.enabled`; it does not delete or disable each `task_reminders` row.
- Due task query joins the parent and requires `ur.enabled=1`, so task reminders are not selected while the parent is disabled.
- Re-enabling the parent does not systematically shift all task reminder next_at values. An already-overdue open task reminder can become eligible immediately.
- This preserves task schedules while opted out, but immediate delivery after re-enable is a product behavior that should be explicit.

## Existing test coverage

### SQLite

- `test_reminder_interval_is_persistent_and_controls_daily_and_task_repeats` — verifies stored 72-hour interval and task repeat spacing.
- `test_daily_reminder_advance_uses_configured_interval` — verifies daily reminder advances using configured interval with a fixed UTC clock.
- `test_reminder_schedule_uses_selected_iana_timezone_and_local_time` — verifies Europe/Riga and 08:30 local wall time, plus invalid timezone/time rejection.
- `test_daily_reminder_schedule_normalizes_nonexistent_dst_local_time` — verifies a nonexistent Europe/Riga 03:30 during spring-forward is normalized to 04:30.
- `test_task_reminders_follow_due_date_reschedule_and_completion` — covers task due date/reschedule/completion and reminder eligibility in sequential flow.

### PostgreSQL

- `test_postgres_reminder_interval_is_persistent_and_controls_repeat` — verifies interval persistence and task repeat spacing.
- `test_postgres_reminder_schedule_uses_selected_timezone_and_local_time` — verifies Europe/Moscow and 09:15 local wall time.
- `test_postgres_task_reminders_follow_due_date_reschedule_and_completion` — covers task reminder lifecycle sequentially.
- `test_postgres_reminder_enable_due_recheck_advance_and_disable` — covers ordinary reminder due/re-check/advance/disable sequentially.

These tests are source-authored. G239 did not execute them. The reviewed suite has no direct case for DST fall-back ambiguity, a task reminder crossing a DST transition, interval change while disabled, timezone/time change while disabled followed by re-enable, or local-date rendering around UTC midnight.

## Findings and acceptance questions

### G239-F01 — MEDIUM: two distinct interval semantics

Ordinary reminders interpret 24/48/72/168 as local calendar-day multiples at a configured wall-clock time. Task repeats interpret the same values as exact elapsed hours. Around DST transitions, the two reminder classes can differ by one hour.

**Recommended product contract:** keep ordinary financial check-ins at the chosen local time; keep task repeats at exact elapsed intervals, because their repeat cadence is a delay after a delivery. Document this distinction in the user-facing settings help. This is a recommendation, not an approved change.

### G239-F02 — MEDIUM: ambiguous local time at DST fall-back is not explicitly specified

The source normalizes nonexistent spring-forward times by UTC round-trip. It does not explicitly choose or document a fold policy for a wall-clock time that occurs twice during fall-back. Python's default ZoneInfo construction selects the default fold unless code says otherwise.

**Required acceptance:** choose whether the first or second occurrence of an ambiguous local time is used, and add tests for the selected policy in both SQLite-independent pure scheduling tests and the storage-level call path.

### G239-F03 — MEDIUM: task reminder display date is not localized

The task reminder body formats the stored due_at timestamp without conversion to the user's configured timezone. Since plan creation stores UTC ISO timestamps, users near UTC date boundaries may see a different date from their local calendar.

**Required acceptance:** decide whether task due dates are UTC calendar dates or user-local calendar dates. If local, convert for display only and keep the canonical stored instant unchanged. Ensure `/calendar`, task reminder text and reschedule confirmation use one consistent convention.

### G239-F04 — MEDIUM: opt-in can release overdue task reminders immediately

Global opt-out preserves task-level next_at. Re-enable restores the parent gate but does not apply a grace/shift policy to overdue task rows. A previously overdue task may be sent on the next worker iteration.

**Required acceptance:** choose one policy: deliver overdue reminders immediately, shift them to the next configured interval, or suppress stale occurrences and schedule a fresh one. The choice should be consistent across SQLite and PostgreSQL and clearly described to users.

### G239-F05 — LOW/MEDIUM: settings changes can make a previously due task reminder eligible immediately

Changing interval updates next_at for already-sent tasks using last_sent_at + new interval. Shortening an interval can put next_at in the past. This appears consistent with an interval measured from last delivery, but immediate eligibility should be intentional and tested.

### G239-F06 — MEDIUM: first task reminder ignores daily wall-clock setting

This is consistent with the existing user-facing message that first task notifications remain anchored to task deadlines. It should remain an explicit invariant: timezone/daily_time control the overview reminder, not the initial task reminder. The displayed calendar date issue in F03 is separate.

### G239-F07 — LOW: DST gap behavior has one positive case, fold and transition cadence remain untested

The spring-forward normalization is implemented and tested for one Europe/Riga example. The suite does not establish fall-back behavior, 48/72/168-hour behavior across DST, or task-repeat local-time shift after DST.

## Recommended contract matrix before implementation

| Dimension | Existing behavior | Recommended explicit acceptance |
|---|---|---|
| Daily overview time | Local wall-clock time in selected IANA zone | Preserve local wall-clock time |
| Daily interval 24/48/72/168 | Calendar-day multiples | Preserve local time; elapsed UTC duration may vary at DST |
| First task reminder | Anchored to task due_at | Keep anchored to due_at |
| Task repeat interval | Exact elapsed hours from last send attempt | Keep exact elapsed interval unless product chooses otherwise |
| Spring-forward nonexistent time | Normalize to first valid local time | Keep and expand tests |
| Fall-back ambiguous time | Default fold, undocumented | Explicitly choose first/second occurrence |
| Task due-date display | Stored timestamp's date component | Decide UTC vs user's local date and make UI consistent |
| Re-enable after opt-out | Overdue task rows may be immediately eligible | Explicit immediate/shift/suppress policy |
| Change interval after last send | next_at = last_sent_at + new interval | Preserve unless product rejects immediate due case |
| Change settings while disabled | Stored next_at preserved; enable recomputes overview schedule | Keep; add regression tests |

## Dependencies and non-actions

- G238 worker delivery lifecycle and race conditions remain open.
- G233 consent/send race and UNKNOWN outcome gaps remain open.
- G201/G203 UserAuthorizationFence, G34 lifecycle and global lock-order proof remain prerequisites for durable delivery implementation.
- No owner decision is inferred from this audit.
- No source/test/schema/DDL change, test run, compile, GitHub Actions, DB/Neon inspection, Telegram/provider API, production, deployment, merge or PR workflow operation was performed.
- No implementation or test-authoring permission is created by this document.

## Next safe step

G240 should consolidate G233/G236/G238/G239 into one reminder delivery acceptance contract: occurrence identity, authorization boundary, schedule revision CAS, time semantics, UNKNOWN recovery and cross-database parity. Keep documentation-only until the exact implementation/test/DB permissions and unresolved owner decisions are separately approved.
