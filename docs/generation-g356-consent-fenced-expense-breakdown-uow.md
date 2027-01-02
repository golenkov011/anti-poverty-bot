# Generation G356 — consent-fenced expense breakdown UoW

Date: 2026-12-28

## Goal

Move user-facing expense breakdown save, read and delete operations into the purpose-bound USER_DATA transaction while preserving current paid-access, consent and 30-day retention behavior.

## Contract and composition

- Added `ExpenseBreakdownSnapshot` and `UserDataExpenseBreakdownCapability`.
- Reminder and expense preference contracts were extracted into `user_data_preference_contracts.py`, keeping the core `transaction_uow.py` contract module below the 1,000-line inspection threshold.
- Exposed the expense capability only through the USER_DATA composed UoW/capability set.
- Added a dedicated SQLite adapter in `sqlite_user_data_expense_capability.py`.
- Wired the adapter through the SQLite capability builder and transaction manager.
- Reused the existing `expense_breakdowns` table; no DDL or migration.

## Authorization and retention rules

- Every operation requires the same user's Authorization Fence to be locked first in the current USER_DATA transaction.
- Saving rechecks the exact current privacy-consent version, unblocked fence and active unexpired subscription inside the same transaction as the write.
- Reading requires current consent and an unblocked fence. It intentionally does not require an active subscription, preserving the existing `/expenses_view` behavior.
- Expired records are deleted atomically when read; the existing 30-day expiry remains unchanged.
- User-requested deletion remains available after privacy revoke or subscription expiry; it does not read the stored report.
- The adapter validates category count, trimmed category length, duplicate names, exact integer amounts and the configured maximum amount.
- The global background cleanup of expired rows remains a separate maintenance operation; this migration covers user-facing command paths.

## Runtime integration

- Added `save_expense_breakdown_uow`, `get_expense_breakdown_uow` and `delete_expense_breakdown_uow` service wrappers.
- `/expenses_done` now saves through the UoW and handles a concurrent consent/entitlement loss without claiming the report was saved.
- `/expenses_view` reads through the UoW.
- `/expenses_delete` deletes through the UoW, including after consent revoke.
- The inspected `commercial.py` command paths no longer call the legacy direct save/read/delete helpers. Legacy helper definitions remain for compatibility.

## Regression tests authored

New file: `tests/test_expense_breakdown_uow.py`.

Eight test functions cover fifteen pytest cases:
- save/read round-trip and exact 30-day expiry;
- save denial without consent, with blocked fence, or after subscription expiry;
- read access with consent but without an active subscription;
- read denial after privacy revoke;
- atomic lazy deletion of expired reports;
- deletion after consent revoke and subscription expiry;
- invalid item counts, categories, amounts and duplicates;
- Authorization Fence lock-order enforcement.

Tests have not been executed.

## Remaining financial-history issue

Financial snapshots are not migrated in G356. In particular, `commercial_storage.finalize_diagnostic` is a single multi-table transaction that verifies the final diagnostic progress, writes the completed profile, deletes progress, inserts/trims financial snapshots, archives the previous plan, disables old reminders, creates new tasks/reminders and writes plan revision metadata. It must be migrated as one cohesive capability; extracting only the snapshot insert would weaken atomicity.

The `bot.py` financial-history reads and diagnostic comparison also still use legacy reads after a separate consent preflight. The finalization write itself currently does not acquire the USER_DATA Authorization Fence in the same transaction. This is the next material user-data consistency gap.

## Boundaries and verification

- Source, tests and documentation only.
- No tests, build, lint or runtime execution.
- No PostgreSQL USER_DATA adapter; PostgreSQL remains fail-closed.
- No DDL, migrations, production DB, Telegram API, merge or deployment.
- No GitHub Actions run; the previously exhausted Actions quota was not assumed to have reset.

## Commits

- Regression tests: `1868056f6eeeeff10a78ad8bd6b9c47fc7a7c8a1`
- Contract: `48a8fc9e32b872a7c22e77bb22714077f48f1315`
- Capability set: `c2dd28b040aeb7b203611bba2a003d6651e953b5`
- Manager composition: `fba5c79be1b7a98f405b45afed766cb79db88f09`
- SQLite adapter: `1b3e3b5dc5a24233fb4f41f791ff6b5d7ac1ed29`
- SQLite builder: `a7b0d99e7085dc0d782e76c95e823ada1d5244c4`
- Service wrappers: `2ad38ae7d936afab3a59f586fc1bbb45aed9cb36`
- Runtime integration: `2796f6017dce34657903b52d9dd93576713a5106`
- Preference contract extraction: `7bc141c877039e5c39b339d00c4125f896705b62`, `3669d82c7cb1466f8f4e85d438360a4ee8e25e45`

