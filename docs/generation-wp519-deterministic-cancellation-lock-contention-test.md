# WP519 - strengthen the cancellation lock-contention regression test

## Scope

Address the WP518 test-quality finding without changing application behavior.

## Test change

The two-connection account-close race test now uses a dedicated SQLite
Connection subclass for the worker connection. Its `execute` override signals
an Event immediately when the worker reaches the exact `BEGIN IMMEDIATE`
statement. The test waits for that signal while the preparation UoW is still
open and asserts that the account-close future has not completed. It then
exits the first UoW, waits for account close to finish, and verifies that the
fence is blocked and the pending confirmation cannot be claimed.

This is stronger than the previous Event, which was set before the worker
entered `begin_account_close` and did not establish that SQLite write-begin
had been reached.

The test does not use sleeps as its correctness mechanism. The bounded Event
and Future timeouts are failure bounds; the ordering assertion is tied to the
observed `BEGIN IMMEDIATE` attempt while the first transaction is held.

## Verification boundary

The test source is saved in GitHub. It has not been executed in this
environment, so its runtime behavior is not yet confirmed. No application
source, schema, SQL migration, production configuration, Neon, Infrlo,
Telegram, payment provider, Actions workflow, merge or deployment was changed.

Baseline: `9a0a2a06766b6d72aa79657bc369efa57d8fd9cd`
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
