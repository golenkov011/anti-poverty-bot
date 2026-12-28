# Generation G350 — A4.5 user-data writer/reader coverage audit

Date: 2026-12-28

## Scope and method

Static source inventory on the active integration branch. Inspected `bot.py`, `commercial.py`, `commercial_storage.py`, `storage.py`, `sqlite_user_data_capabilities.py`, `sqlite_user_data_reminder_capability.py`, `sqlite_user_data_expense_capability.py`, `sqlite_payment_capabilities.py`, and the user-data UoW contracts/builders. This is a source audit, not a runtime trace or proof that no other dynamic caller exists.

## Current transaction-bound paths

| Data / operation | Current boundary |
|---|---|
| Privacy consent acceptance, revoke, account close | A3 USER_DATA lifecycle UoW in SQLite; PostgreSQL fail-closed |
| Paid progress snapshot | A4.1 USER_DATA paid-follow-up capability |
| Mark task done + reminder disable + calendar adaptation | A4.1 USER_DATA paid-follow-up capability |
| Manual task reschedule + history + reminder update | A4.1 USER_DATA paid-follow-up capability |
| AI consent opt-in/revoke | A4.2 AI-only capability in USER_DATA UoW |
| AI quota reservation + request creation | A4.2 same transaction as consent/entitlement checks |
| AI provider dispatch authorization | A4.2 immediate pre-provider UoW checkpoint |
| AI answer delivery authorization | A4.3 post-settlement UoW checkpoint |
| Payment, refund and Telegram subscription update flows | Existing purpose-specific payment UoWs; outside this user-data inventory |

## Remaining direct or legacy paths

### Diagnostic profile and in-progress questionnaire

- Completed in G351: `bot.py` now saves, reads and deletes unfinished diagnostic progress through `UserDataDiagnosticProgressCapability` in the USER_DATA UoW.
- The legacy `storage.py` wrappers `save_progress`, `get_progress` and `delete_progress` remain for compatibility, but no longer have callsites in the inspected `bot.py` runtime.
- Diagnostic start still performs an initial privacy-consent preflight; the actual progress read and every progress write are rechecked atomically against the current consent and Authorization Fence inside the UoW.
- `storage.py` still defines `save_user`, `complete_diagnostic`, and `delete_user`. No direct callsite for these three helpers was found in the inspected `bot.py` and `commercial.py`; they remain legacy callable surfaces until a repository-wide callsite/test audit permits safe removal.

### Plan creation and task carry-forward

- `/carry_task` was migrated in G352 to the paid follow-up USER_DATA capability; the legacy helper remains but the inspected command no longer calls it.
- Premium plan creation was migrated in G353 to `PaymentSettlementCapability.create_premium_plan`, using the existing fenced FINALIZE payment UoW.
- The capability revalidates the current privacy-consent version, exact paid Premium charge, active Premium subscription and latest-charge identity under the Authorization Fence then Payment lock order.
- It preserves deterministic charge-derived plan identity, prior-plan archival, reminder disabling, new task/reminder creation and revision history.
- The runtime helper still reads the profile after a consent preflight to derive task titles; the authoritative plan write rechecks consent and payment proof atomically.
- The `/done`, `/reschedule`, `/carry_task`, and Premium plan-creation paths are now transaction-bound in the inspected runtime.

### Reminder settings and delivery

- Completed in G355: `/reminders` settings reads, enable/disable, interval, timezone and daily-time changes now use `UserDataReminderSettingsCapability` inside the USER_DATA UoW.
- Reads and paid schedule/enable writes recheck the Authorization Fence, exact current privacy version, and active unexpired subscription inside the same transaction.
- Turning reminders off remains available after privacy revoke or subscription expiry; it does not require paid access and does not read the user's stored preferences after consent is unavailable.
- Interval changes preserve the existing behavior of recalculating already-sent open task reminders from their last-send timestamp.
- The reminder worker's consent/entitlement opt-out path now uses the same fenced capability.
- The legacy storage helpers remain defined for compatibility, but the inspected `commercial.py` command and worker paths no longer call them.
- Reminder worker due-list reads, eligibility rechecks, and post-send advancement remain separate storage transactions. No durable claim/lease exists; G349 records why a source-only workaround is unsafe.
- A4.4 still requires additive claim/lease schema and adapters before implementation.

### Financial snapshots and expense data

- Completed in G356: expense-breakdown save, read, and user-requested delete now use a dedicated USER_DATA capability.
- Saving rechecks current privacy consent and active unexpired paid entitlement in the same transaction. Reading requires current consent but preserves the existing behavior that viewing a saved report does not require an active subscription. Deletion remains available after consent revoke or subscription expiry.
- The existing 30-day expiry is preserved. The worker's global expired-record cleanup remains a separate maintenance operation; it is not a user-facing read/write path.
- Financial-history reads in `bot.py` and the snapshot/profile/plan write inside `commercial_storage.finalize_diagnostic` remain legacy paths.
- `finalize_diagnostic` is one atomic multi-table operation: it verifies final diagnostic progress, writes the completed profile, deletes progress, inserts and trims financial snapshots, archives the previous plan, disables reminders, creates new tasks/reminders and writes plan revision metadata. It must migrate as one cohesive capability; splitting only the snapshot insert would weaken its existing atomicity.
- The inspected `bot.py` reads financial history after a separate consent preflight. The finalization write itself currently does not acquire the USER_DATA Authorization Fence in the same transaction. This is a material race that requires the cohesive finalization migration.

### AI usage settlement and reconciliation

- AI request reservation is now transaction-bound to AI consent.
- Post-provider usage settlement and admin reconciliation remain separate accounting/reconciliation transactions. They must continue to settle confirmed provider costs even if the user revokes consent after dispatch; this is not permission to send additional data to the provider or deliver the answer.

## Legacy deletion helpers

- `commercial_storage.delete_account_data` remains a direct multi-table delete plus local subscription update, without the A3 ACCOUNT_CLOSE fence/cancellation receipt flow.
- The only occurrence found in the inspected application files was the function definition in `commercial_storage.py`; no callsite was found in `bot.py` or `commercial.py`.
- `storage.delete_user` deletes diagnostic rows directly and has no callsite found in the inspected runtime modules.
- Neither helper is removed in this audit. Dead-code removal needs a full repository/test callsite review and is kept separate from behavior changes.

## Priority order

1. Diagnostic progress read/write/delete migration is completed in G351; concurrent revoke/write runtime tests remain unexecuted.
2. Premium plan creation is completed in G353; carry-forward is completed in G352.
3. Reminder settings reads/writes are completed in G355; implement the A4.4 durable delivery lease only after schema approval.
4. Expense-breakdown commands are completed in G356. Migrate diagnostic finalization and financial-history reads as one atomic profile/snapshot/plan capability.
5. Continue repository-wide inventory of AI usage/admin reconciliation and other remaining writers, without suppressing confirmed provider-cost settlement.
6. Only after repository-wide callsite proof, remove unused legacy deletion/profile helpers.

## Verification limitations

- Static inspection only; no tests, build, lint or runtime execution.
- No database or production access.
- No schema, DDL, migration, Telegram, provider, merge or deployment changes.
- PostgreSQL USER_DATA adapter remains absent and fail-closed.
