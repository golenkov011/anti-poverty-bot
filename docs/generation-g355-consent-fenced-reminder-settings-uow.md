# Generation G355 — consent-fenced reminder settings UoW

Date: 2026-12-28

## Goal

Move user-facing reminder preference reads and writes into the existing purpose-bound USER_DATA transaction. Preserve the paid-access rules and reminder scheduling behavior while keeping opt-out available after paid access expires or privacy consent is revoked.

## Contract and composition

- Added `ReminderSettingsSnapshot` and `UserDataReminderSettingsCapability` as backend-neutral contracts. During G356, the preference contracts were extracted into `user_data_preference_contracts.py`; `transaction_uow.py` composes them into USER_DATA.
- Exposed the capability only through `UserDataComposedUnitOfWork` / `UserDataCapabilitySet`.
- `transaction_manager.py` validates and composes the capability as part of USER_DATA.
- SQLite builder wires a dedicated adapter in `sqlite_user_data_reminder_capability.py`; the feature-specific adapter is isolated from the already-large general user-data capability module.
- No new tables or columns; existing `user_reminders`, `task_reminders`, `action_tasks`, `subscriptions`, `privacy_acceptances` and Authorization Fence records are reused.

## Authorization rules

- Every operation requires the same user's Authorization Fence to be locked first in the current USER_DATA transaction.
- Reading settings requires an unblocked fence and the exact current privacy-consent version.
- Enabling reminders or changing interval/timezone/daily-time requires current consent and an active, unexpired subscription, checked inside the same transaction as the write.
- Disabling reminders is an opt-out operation and remains available even when privacy consent is missing/revoked or the subscription has expired. If consent is unavailable, the adapter does not read the user's stored preferences; it only disables an existing row.
- Invalid intervals, IANA timezones and local HH:MM values are rejected before writes.

## Runtime integration

- `commercial_storage.get_reminder_settings_uow` and `update_reminder_settings_uow` are the service boundary.
- `commercial.py /reminders` read, toggle, interval, timezone and daily-time paths now use these UoW helpers.
- The reminder worker's consent/entitlement opt-out paths also use the UoW helper.
- Legacy direct storage helpers remain defined for compatibility. The inspected `commercial.py` command and worker paths no longer call them.

## Scheduling behavior preserved

- Default settings remain interval 24 hours, UTC, daily time 09:00, disabled.
- Enabling calculates the next daily reminder using the configured timezone and preserves the existing DST-gap normalization behavior.
- Interval changes continue to recalculate already-sent open task reminders from `last_sent_at + interval`.
- Timezone and daily-time changes update the user reminder schedule but do not rewrite task-specific reminder timestamps.

## Regression tests authored

New file: `tests/test_reminder_settings_uow.py`.

Eleven test functions cover fourteen pytest cases:
- read stored preferences and safe defaults;
- deny reads without current consent or with a blocked fence;
- deny schedule changes after subscription expiry;
- preserve enabled state and recalculate sent task reminders on interval change;
- permit disabling after consent revoke and subscription expiry;
- deny enabling without consent/paid access and permit enabling with valid access;
- reject invalid interval, timezone and local time;
- enforce Authorization Fence lock order;
- update timezone and daily time without losing enabled state;
- reject multiple simultaneous setting mutations.

Tests have not been executed.

## Important non-goals / remaining risk

- G355 does not add a durable reminder-delivery claim/lease. The reminder worker still has a check/send race and separate post-send advancement. G349's schema/lease design remains the prerequisite; no schema approval was included in this work.
- This change does not migrate all reminder worker reads or delivery advancement into a UoW.
- PostgreSQL USER_DATA adapter is still absent and fails closed.
- No DDL, migrations, production DB, Telegram API, merge, deploy, build, lint or runtime verification was performed.
- GitHub Actions quota was previously exhausted through 2027-01-01; no workflow run was started.

## Commits

- Test contract: `b0c2d222d0d087a3dff1c2fca2b9886ba70a95be`
- Reminder settings test coverage: `2c106f6c3b838b94553c755e73bee5aba334c32f`
- UoW contract: `88d1b55ea1dae44d1820ae63d2871610ba74f1be`
- Capability set: `e619f6e73a03159e66dd31c9acd92d272171ee85`
- Manager composition: `39ca48dbdce2b30dce2470b06ff8ae9156216aeb`
- Initial SQLite implementation: `ce9511bcc995d63ac62a2d6609b1fd493fb6fd3b`
- SQLite builder: `f433d34ee6ca4ab2d13718e892471cbaf39a5140`
- Validation and SQLite row compatibility: `f94930b466fc7673d43fce579baf380ab51de82c`, `cf1ed0e1e90bdb1c5bb54cbd6966dbba3f050e1a`
- Isolate adapter module: `d83af01d60421d441f4627e5837a9a5a172217f4`, `741776f14528c07c1bb26cc4febd0af7f50e3e3e`
- Import cleanup: `267970d6369fbf6ef7694f856d4904862dbfc48e`, `4827e1debea434f4082b85cf456ea63e36874d56`
- Service wrappers: `93042cd93a6c27bbb90890bc563188040f6f8923`
- Command integration: `694e6758f63cf85745bcadf3d4d625976b67361b`
- Worker opt-out integration: `56a4d65c0caf143add773675b6634290e15bf9a9`

## Verification status

- Static source review only.
- Test code is authored but not executed.
- No Actions run, no database changes, no production changes.
