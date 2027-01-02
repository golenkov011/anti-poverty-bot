# G485 — O484 subscription-update inbox schema implementation

Date: 2026-12-30
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Scope: source-controlled SQLite migration, read-only schema readiness, and regression-test authoring only.

## 1. Implemented O484-01 A

Added migration:

- Key: `20261230_005_telegram_subscription_update_inbox`
- File: `migrations/sqlite_telegram_subscription_update_inbox_v5.sql`
- Predecessor: schema version 4
- Result: schema version 5
- SHA-256: `6b28bdb7451e31fb1656ea6eb72eb5031576c98cd2366908261924a4bf28ca61`

The migration creates the two tables already consumed by the T1/T2 SQLite capabilities and O483 recovery lookup:

- `telegram_subscription_update_inbox`
- `telegram_subscription_update_conflicts`

The inbox preserves the existing field/state contract: composite bot/update identity, positive user identity, HMAC-SHA256 digest metadata, provider state, receipt time, receipt status, optional chain/sequence/review metadata, and processing time. No raw invoice payload is stored.

Three indexes cover:
- T2 pending updates by user/status/receipt order;
- O483 exact provider-receipt lookup by bot/user/receipt order;
- O483 conflict lookup by bot/user/update identity.

## 2. Readiness contract

`sqlite_migrations.py` now supports schema version 5.

Normal startup remains read-only. Readiness now fails closed if:
- either table is missing;
- inbox or conflict columns differ from the exact expected set;
- required indexes are missing, attached to the wrong table, or have different column order;
- key schema constraints are absent;
- persisted identity, digest, state, or sequence values violate the contract.

The explicit migration runner applies the migration only when deliberately invoked. This change does not add migration execution to ordinary startup.

## 3. Regression coverage authored

Updated:
- `tests/test_sqlite_schema_readiness.py`
- `tests/test_sqlite_migration_manifest.py`

Added readiness cases for a missing inbox table, missing conflict index, and an incompatible extra raw-payload column. Added a migration-manifest structural test and advanced the expected schema version in the existing migration-chain tests.

## 4. Verification status

- Performed an isolated in-memory SQLite DDL smoke check for table creation, receipt insertion, T2 processed-state update, conflict insertion, schema contract tokens, and index ownership/column order.
- The smoke check succeeded.
- The repository pytest suite, Python compile, GitHub Actions, and full migration-runner tests have not been executed.
- No database file, Neon branch, production storage, or Infrlo storage was accessed or changed.
- No Telegram/provider calls or payment actions were made.
- No merge or deployment was performed.

## 5. Remaining integration work

Continue O483 review and verify the full provider-evidence recovery flow against the now source-controlled schema. Test execution remains pending until a permitted test environment is available. The SQLite v5 migration must not be applied to any live database without separate explicit authorization.
