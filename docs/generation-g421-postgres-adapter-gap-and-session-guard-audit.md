# G421 — PostgreSQL adapter gap and session guard audit

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G389, G391, G395, G396, G398, G420 and session correction 78e8892d64214391ecce9a786f6323ed501ad17d
Scope: source-only audit plus a narrow correction to the existing PostgreSQL session guard; no adapter implementation, SQL execution, database access or runtime switch.

## 1. Executive result

The PostgreSQL transaction session/factory is a lifecycle foundation, not a complete application backend.

Current source contains:
- a psycopg 3 connection/session factory;
- backend-neutral UoW contracts and manager composition;
- PostgreSQL source DDL for Authorization Fence, migration ledger and generic ExternalOperation tables;
- SQLite capability implementations used by the live service composition.

Current source does not contain:
- a PostgreSQL capability builder/composition module;
- PostgreSQL implementations of the USER_DATA capability set;
- PostgreSQL payment, settlement, refund, subscription-update, cancellation or ExternalOperation repository adapters;
- a PostgreSQL readiness/catalog collector implementing the G396 fingerprint contract;
- PostgreSQL payment/UoW parity tests.

The service modules for payment refund and subscription cancellation still explicitly reject non-SQLite storage and construct the SQLite transaction manager. Payment and subscription PostgreSQL runtime therefore remains **NOT READY / FAIL CLOSED**.

## 2. Important correction to earlier schema-gap wording

G391 correctly described the source state at its own inspection point, but its statement that PostgreSQL ExternalOperation DDL was absent has since been superseded by G395.

The current source tree contains:
- G374: `migrations/postgres_user_authorization_fence_v1.sql`;
- G376: `migrations/postgres_schema_migrations_ledger_v1.sql`;
- G395: `migrations/postgres_external_operation_schema_v2.sql`;
- G395 manifest v2, with a design-only version chain 0 → 1 → 2.

G395 adds four generic ExternalOperation tables, ten secondary indexes, three RESTRICT foreign keys, and immutable audit triggers. G396 defines the PostgreSQL 17 catalog fingerprint contract for six migration-managed infrastructure tables.

These are source artifacts only. The manifest explicitly keeps target inspection, ledger bootstrap, migration execution, runner implementation and production use unauthorized. No live PostgreSQL catalog was inspected. G396 golden catalog values still require a separately approved disposable PostgreSQL 17 target.

The existence of these DDL artifacts does not create the missing application adapters and does not prove that the artifacts have been applied to any database.

## 3. Transaction session boundary

Reviewed:
- `postgres_transaction_session.py`;
- `transaction_uow.py`;
- `transaction_manager.py`;
- `sqlite_transaction_session.py`;
- `sqlite_payment_capabilities.py`;
- `payment_refund_service.py`;
- `subscription_cancellation_service.py`.

The PostgreSQL session owns a private psycopg connection, starts one explicit transaction, exposes a purpose-specific capability builder supplied by its caller, and treats commit failure as an unknown outcome. This is a useful low-level boundary.

However, the session deliberately injects `CapabilityBuilder`; it does not supply the builder or concrete adapters. No PostgreSQL builder/composition implementation was found in the active branch tree.

The existing generic manager expects complete typed capability sets. A partial builder or direct-SQL fallback would violate the established UoW boundary.

## 4. G421 defect found and corrected

### Finding

Six PostgreSQL session capability methods called `self._mark_built()` after calling `_build()`.

No `_mark_built` method exists on `PostgresTransactionSession`. More importantly, `_build()` already sets `_capabilities_built = True` before invoking the injected builder. The extra calls were both undefined and redundant.

When a builder returned a valid capability result, these methods would raise `AttributeError` instead of returning it. The affected paths were:
- payment capability set;
- refund capability set;
- payment inbox;
- subscription-update inbox;
- subscription-update application;
- read-only readiness.

### Correction

Removed the six undefined calls. Kept the one-shot guard in `_build()` unchanged.

Added two regression tests:
- `test_payment_capability_set_is_returned_once`;
- `test_refund_capability_set_is_returned_once`.

Both tests assert that a valid set is returned and that a second capability build is rejected by the existing one-shot guard.

Changed files:
- `postgres_transaction_session.py`;
- `tests/test_postgres_transaction_session.py`.

Commit: `78e8892d64214391ecce9a786f6323ed501ad17d`.

Fetched the branch ref and both files after the commit. The branch HEAD and file blob IDs matched the new commit. No `_mark_built` references remain in `postgres_transaction_session.py`.

## 5. Test and integration evidence limits

The correction and regression tests are committed, but test execution was not performed.

The existing `tests/test_postgres_transaction_session.py` contains a readiness-capability test that exercises the same invalid call path; it was not run in this task.

The existing `tests/test_postgres_integration.py` is not PostgreSQL UoW parity evidence. Its fixture calls the legacy `storage.init_db()` and `commercial_storage.init_commercial_db()` initializers, and its tests exercise legacy direct-storage functions. It does not instantiate the missing PostgreSQL capability builder or prove the new payment/refund/cancellation UoWs.

No PostgreSQL test target was selected or contacted. No Neon connection, migration, catalog query, test run, GitHub Actions run, Telegram/provider call, production configuration, merge or deployment occurred.

## 6. Required implementation sequence

1. Separately approve one isolated PostgreSQL 17 test target, schema, role and recovery boundary.
2. Complete migration runner/bootstrap/readiness/fingerprint work under its own approval.
3. Implement and test the PostgreSQL Authorization Fence and shared transaction capability builder.
4. Implement the PostgreSQL ExternalOperation repository/coordinator and payment-scope locking.
5. Implement payment intent, inbox, settlement and review capabilities.
6. Implement subscription update inbox/application and cancellation capabilities.
7. Implement refund capability using the same fence, payment lock and ExternalOperation transaction boundary.
8. Add purpose-by-purpose PostgreSQL integration, concurrency, rollback and commit-unknown tests.
9. Only then consider wiring service managers to PostgreSQL, followed by separate security, backup and commercial readiness review.

Do not switch any service to PostgreSQL while the capability builder or any required capability is missing.

## 7. Scope and non-actions

- No PostgreSQL adapter was implemented.
- No DDL, migration runner, GRANT, role, schema or database was changed.
- No live database, Neon, Telegram or provider was accessed.
- No tests or GitHub Actions were run.
- No production backend/configuration was changed.
- No PR, merge or deployment was performed.
- The G416 legacy-inbox cleanup gate remains unchanged.

## 8. Verdict

The narrow PostgreSQL session defect is corrected in source and guarded by new tests, but it is not runtime-verified yet.

The project still lacks the PostgreSQL capability implementation required by the existing transaction manager. PostgreSQL payment, refund and subscription runtime remains **NOT READY / FAIL CLOSED**. SQLite remains the only approved runtime path for these services.
