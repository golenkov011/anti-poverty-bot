# G345 — A4.1 atomic paid progress access

Дата: 28.12.2026
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`
Статус: source changes committed; regression tests authored but not executed.

## Scope

A4.1 migrates only the paid `/progress` read path to a purpose-bound user-data capability. It does not claim that all paid follow-up commands are race-free.

## Implementation

- Added backend-neutral `PaidFollowupProgressSnapshot` and `UserDataPaidFollowupCapability`.
- Exposed the capability only through the existing `USER_DATA` UoW and validated it in `DefaultTransactionManager`.
- Added `SQLiteUserDataPaidFollowupCapability`. It requires an active owning transaction and the exact same user's authorization fence to be locked first.
- Inside that transaction it verifies:
  - authorization fence exists and is not dispatch-blocked;
  - explicit privacy acceptance exists for the current `PRIVACY_NOTICE_VERSION`;
  - subscription row is active and not expired at the supplied timezone-aware timestamp.
- The same transaction then reads active task progress, adherence, repeated manual reschedules and the latest two financial snapshots.
- Migrated `/progress` to consume that one immutable projection instead of performing separate consent, entitlement and product-data queries.
- If access cannot be established or storage fails, the handler fails closed and returns no financial progress data.
- PostgreSQL remains unsupported by this user-data adapter and therefore fails closed through the existing backend selector. No implicit SQLite fallback was added.

## Concurrency property

For SQLite, the existing USER_DATA transaction begins as a write transaction and uses the same fence-first transaction path as privacy revoke. A concurrent revoke cannot commit between the access decision and the progress projection read. The transaction is committed before the Telegram response is sent.

The projection contains only the fields needed to render `/progress`; no general-purpose SQL or raw connection is exposed to the handler.

## Tests

Added `tests/test_paid_followup_uow.py` with four test functions (six parameterized/execution cases) covering:
1. one authorized projection returns entitlement and progress in the same UoW;
2. missing current privacy consent fails closed;
3. blocked authorization fence fails closed;
4. expired entitlement fails closed;
5. fence-first and same-user requirements.

Tests have NOT been executed. No pytest result, CI result, build result or runtime result is claimed. GitHub Actions quota remains unavailable until its scheduled reset.

## Explicitly not included

- Other paid handlers (`/calendar`, `/done`, `/reschedule`, histories, carry-forward, expense analysis, debt/savings planners) still use legacy separate checks and storage calls.
- No PostgreSQL user-data adapter.
- No schema, DDL, migration, bootstrap/backfill, production database or configuration changes.
- No changes to AI consent/dispatch, reminders, Telegram provider calls, payments, billing or subscription state.
- No merge, deploy, `main` changes or CI execution.

## Review notes / next slice

A4.1 is one vertical slice, not completion of the full paid-follow-up boundary. Next is to inventory and migrate mutating task commands with their reads and writes in one UoW, starting with `/done` and `/reschedule`. Each command needs an exact purpose-bound capability rather than a generic repository or raw connection. Calendar adaptation should be migrated only with its full mutation semantics and regression tests.

PostgreSQL support and broader commercial activation remain release blockers until implemented and verified.
