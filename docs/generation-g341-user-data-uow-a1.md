# G341 — A1: fenced user-data UoW foundation

Дата: 28.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: source changes and regression tests authored; test execution not verified.

## 1. Scope delivered

A1 introduces a separate purpose-bound transaction route for user-data lifecycle work without reusing the generic payment composition.

Added:
- `TransactionPurpose.USER_DATA`, write-only.
- `UserDataComposedUnitOfWork`.
- `UserDataCapabilitySet`.
- `UserDataPrivacyConsentCapability` and immutable `UserPrivacyAcceptance` record.
- `DefaultTransactionManager.user_data_unit_of_work()`.
- `TransactionBackendSession.user_data_capabilities()`.
- SQLite session route and purpose-specific capability builder.
- `SQLiteUserDataPrivacyConsentCapability`, which reads the existing `privacy_acceptances` row only after the same user's existing Authorization Fence has been locked.
- Regression tests for purpose isolation, one-shot capability construction, read-only rejection, same-user fence ordering, missing fence fail-closed behavior, missing consent, timestamp validation, and UoW rollback.

## 2. Security and transaction boundaries

The new UoW:
- owns one normal manager-controlled write transaction;
- exposes only `authorization_fence` and `privacy_consent`;
- does not expose Payment, PaymentIntent, ExternalOperation, subscription, raw connection, or general SQL capability;
- uses the same per-UoW lock-order object for the Authorization Fence and consent reader;
- rejects privacy-consent reads until the same user's fence has been acquired;
- fails closed if the fence row is absent;
- does not auto-create or unblock a fence;
- does not perform any provider or Telegram call.

SQLite uses its existing `BEGIN IMMEDIATE` transaction semantics and the existing Authorization Fence capability. No separate user lock table was introduced.

## 3. Deliberately not implemented in A1

This is foundation work, not the complete lifecycle:
- no privacy revoke or account-delete workflow was changed;
- no product data writer was migrated;
- no new consent acceptance/revoke mutation capability was added;
- no AI request fencing or generation token was added;
- no recurring billing consent was implemented;
- no reminder worker was changed;
- no schema, DDL, migration, bootstrap/backfill, PostgreSQL adapter, or production configuration was changed.

The consent capability is intentionally read-only in A1. This avoids exposing a partial revoke/restore API before the atomic lifecycle contract and its writer coverage are implemented.

## 4. Files changed

- `transaction_uow.py` — purpose, record, protocols, composed UoW, capability set, backend and manager contracts.
- `transaction_manager.py` — dedicated user-data UoW construction and runtime capability validation.
- `sqlite_transaction_session.py` — write-only, one-shot capability route.
- `sqlite_payment_capabilities.py` — purpose dispatch and shared fence capability composition.
- `sqlite_transaction_lock_order.py` — lock-order state shared by capabilities in one SQLite UoW.
- `sqlite_user_data_capabilities.py` — isolated privacy-consent reader sharing that lock-order state.
- `tests/test_user_data_uow.py` — SQLite adapter and manager regression tests.
- `tests/test_user_data_uow_contracts.py` — purpose-boundary tests.

## 5. Verification status

Tests authored: 11.

They have **not been executed** in this environment. The local repository checkout is unavailable, and GitHub Actions minutes were previously exhausted until 01.01.2027. The test files were reviewed statically through the GitHub connector, but static review is not a test pass.

No build, lint, pytest, PostgreSQL, Neon, Infrlo, Telegram or production verification is claimed.

## 6. Change history

- `aa94ad4` — transaction contracts and USER_DATA purpose.
- `8d31461` — DefaultTransactionManager user-data route.
- `5b1a48e` — SQLite session route.
- `0774939` — initial SQLite fenced privacy-consent reader.
- `3a5337e`, `fde628c`, `d04c57b`, `8a01181`, `7665a40` — extract shared SQLite lock-order state and isolate/simplify user-data capability outside the large payment adapter.
- `72fab5b`, `71febeb`, `6db57cc`, `ce19b32`, `10ce961` — tighten timestamp validation, test coverage/naming and complete the manager protocol contract.
- `17012df`, `226a4d0`, `5dea42a`, `4d22643`, `88feac6`, `6431874` — regression tests and test corrections.

All commits target only `integration/final-diagnostic-polling-postgres-2026-12-21`. No merge, deploy, main-branch change, database operation, migration, CI run or external call was performed.

## 7. Next safe increment

A1 provides the narrow transaction boundary only. The next increment should be a design/test-first lifecycle capability contract for privacy revoke and account close, including fence transition + data deletion in one UoW, without yet moving all existing writers. Before implementing those mutations, confirm the exact existing fence transition semantics and retained payment/audit evidence. AI revoke remains a separate scoped authorization problem and must not globally block payment or cancellation.
