# G484 — subscription-update inbox schema bootstrap gap

Date: 2026-12-30
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Reviewed HEAD: `9fc5305bc43b6e22c0a02170e5ec78d0a0da26be`
Scope: source/schema decision packet only. No source implementation, migration, database, Telegram, CI, merge, or deployment action is authorized by this document.

## 1. Finding

O483-01 A assumes that the existing Telegram subscription-update inbox is available as a durable schema. Static inspection found that the current SQLite source does not create the two tables required by the already-existing T1/T2 adapter:

- `telegram_subscription_update_inbox`
- `telegram_subscription_update_conflicts`

The capability code reads and writes these tables in `sqlite_payment_capabilities.py`. The service in `subscription_update_service.py` calls that capability. However:

- `commercial_storage.init_commercial_db()` does not create either table;
- `bootstrap_sqlite.py` initializes the legacy application schema and then applies the versioned SQLite migration chain, but migrations v1–v4 do not create either table;
- the current migration manifest has no inbox-schema migration;
- `tests/test_subscription_update_service.py` creates both tables directly in its test fixture, which masks the missing production bootstrap path.

This is a source/schema bootstrap gap. No production database was inspected, so this packet does not claim that a particular live database is missing the tables.

## 2. Impact on O483

The O483 recovery capability now reads both inbox tables inside the existing fenced `PAYMENT_RECOVERY` UoW. If the tables are absent, SQLite raises an error and the recovery claim fails rather than falling back to an operator attestation. This is fail-closed, but it means exact provider-receipt precedence cannot be operationally completed until the inbox schema is created through the supported explicit migration path.

The O483 migration v4 only adds the three approved nullable provenance columns to `payment_recovery_confirmations`; it does not create or alter the inbox tables.

## 3. Recommended owner decision

**O484-01 — approve option A: add the existing T1 inbox schema to the explicit SQLite migration chain.**

The additive migration should create the two tables using the field and state contracts already consumed by `SQLiteSubscriptionUpdateInboxCapability` and `SQLiteSubscriptionUpdateApplicationCapability`:

### `telegram_subscription_update_inbox`

- `bot_identity`, `update_id` as the composite primary key;
- positive `user_id`;
- payload digest, digest algorithm version and digest key version;
- provider state `active`, `canceled` or `failed`;
- receipt timestamp and status `received`, `processed` or `needs_review`;
- nullable `chain_initial_charge_id`, `sequence_epoch`, `failure_reason` and `processed_at`;
- update ID remains non-negative, matching the existing T1 capability contract;
- no raw invoice payload storage.

### `telegram_subscription_update_conflicts`

- bot identity, non-negative update ID, positive user ID;
- incoming fingerprint and receipt timestamp;
- unique conflict identity matching the existing `record_conflict` upsert contract.

Add only the indexes required for the existing T1/T2 and O483 lookup patterns. Preserve the existing T1/T2 state semantics; do not introduce a second update-ordering mechanism or new provider behavior.

The migration must be versioned and explicit. Normal startup remains read-only. Readiness must verify the exact inbox/conflict schema and required indexes and fail closed if they are missing or structurally incompatible.

## 4. Compatibility and boundary

- SQLite only, matching the currently implemented T1/T2 adapter.
- Do not claim PostgreSQL parity; `subscription_update_service.py` currently rejects non-SQLite backends.
- Do not create the tables from ordinary startup or `init_commercial_db()`.
- Do not apply any migration to a database as part of this source-only work.
- No Telegram/provider calls, payment activation, production configuration, merge or deployment.

## 5. Approval requested

Approve **O484-01 A** to author the versioned SQLite inbox/conflict migration, read-only readiness checks and regression tests, then complete O483 integration against that schema.

Alternative B is to defer provider-receipt precedence and retain the current manual recovery behavior. This is not recommended because it leaves the approved G436 exact-receipt-first policy unimplemented.

Approval of option A authorizes source, test and migration-artifact authoring only. It does not authorize applying the migration to any database or changing production.

## 6. Verification and non-actions

- Finding is based on static inspection of the current branch source and migration inventory.
- No tests, compile, CI or runtime checks were run.
- No database or migration was executed.
- No Telegram/provider API was called.
- No production settings, secrets, merge or deployment were changed.
