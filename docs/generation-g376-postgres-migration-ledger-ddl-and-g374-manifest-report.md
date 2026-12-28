# G376 — PostgreSQL migration ledger DDL and G374 manifest proposal

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: 1dc4dfd954ba2dddedcba335fefa868fd4f0dded
Scope: source-controlled DDL, static contract tests and proposed manifest only.

## 1. Authority and boundaries

Implemented only the G376 scope approved by the owner:
- PostgreSQL migration-ledger DDL;
- structural/static contract tests;
- a proposed immutable manifest assigning a candidate key and version to G374 and pinning exact artifact hashes.

No database target was inspected or contacted. No SQL was executed. No ledger bootstrap, migration, fence seeding, runner, advisory lock, recovery routine, readiness integration, runtime wiring, merge, PR or deployment was performed.

The manifest deliberately remains `PROPOSED_NOT_APPROVED_FOR_EXECUTION`. This generation does not approve any target or execution.

## 2. Ledger DDL

Added `migrations/postgres_schema_migrations_ledger_v1.sql`.

The receipt table has the approved four-field logical shape:
- `migration_key TEXT`: primary key; grammar check `gNNN_lowercase_slug`;
- `checksum TEXT`: exactly 64 lowercase hexadecimal characters;
- `applied_at TEXT`: canonical UTC timestamp shape `YYYY-MM-DDTHH:MM:SSZ`;
- `schema_version BIGINT`: positive and unique.

Immutability:
- row-level BEFORE UPDATE OR DELETE trigger;
- statement-level BEFORE TRUNCATE trigger;
- shared trigger function raises SQLSTATE `55000`.

The DDL intentionally contains no role-specific GRANT statements. Actual database role names/ownership are target-specific. The later deployment contract must keep table ownership and superuser credentials outside runtime, give the runner SELECT/INSERT only, and give runtime SELECT only or no ledger access. Trigger protection does not defeat the table owner/superuser.

Timestamp CHECK validates canonical textual shape, not calendar correctness. The future runner must parse and validate actual date/time ranges before insertion.

## 3. G374 candidate key, version and checksum

Added `migrations/postgres_migration_manifest_v1.json`.

Proposed assignment:
- key: `g374_user_authorization_fence`;
- expected predecessor schema version: `0`;
- resulting schema version: `1`;
- G374 artifact SHA-256: `e1bba4f729146cb9c05fa682cc42da7cd5902000f645abac383b25b438fa939f`.

The G374 raw artifact was checked as UTF-8 without BOM, LF-only, final LF; byte length 2,882. The hash is over the exact stored bytes.

Ledger bootstrap:
- artifact: `migrations/postgres_schema_migrations_ledger_v1.sql`;
- SHA-256: `ac49351b99cda9a74553dbad79a5a3b3643997a318381367b9dcdc70d3046a57`;
- byte length: 2,632.

The ledger bootstrap is a separately controlled baseline operation and is not self-recorded. Schema version zero is valid only after the baseline is independently established on an explicitly approved isolated target. An empty ledger alone never proves that the database is empty or at version zero.

The candidate G374 key/version remain proposals until separately approved. The migration file is not to be edited after key/checksum approval; any correction requires a new key and schema version.

## 4. Static tests

Added `tests/test_postgres_migration_ledger_schema.py` with eight test functions covering:
1. exact four-field ledger shape;
2. key, checksum, timestamp-shape and positive-version checks;
3. primary and unique constraints;
4. UPDATE/DELETE trigger contract;
5. TRUNCATE trigger contract;
6. proposed G374 key/version/predecessor;
7. manifest hashes against exact raw artifact bytes;
8. explicit non-self-recorded bootstrap boundary.

Tests are authored but NOT executed. No pytest, compile, GitHub Actions, live PostgreSQL or migration integration test was run. Static text tests do not prove PostgreSQL parser/runtime behavior, trigger privilege semantics, transaction atomicity or advisory-lock serialization.

## 5. Review notes and remaining gates

- The DDL is additive and has no foreign keys, data writes, backfill, seed, role grants or environment-specific target assumptions.
- No migration runner is present. G375's exact-target allowlist, transaction advisory lock, atomic DDL+receipt commit, unknown-outcome reconciliation and structural fingerprint requirements remain unimplemented.
- No schema migration was applied. No user authorization fences were created.
- The ledger bootstrap itself needs an explicit, target-specific bootstrap/backup/recovery procedure and owner approval.
- G374 key/version/checksum and the ledger bootstrap checksum require separate owner approval before any migration can be treated as executable.
- Readiness, PostgreSQL USER_DATA adapters, isolated PostgreSQL integration tests and production activation remain separate work packages/approval gates.

## 6. Files added or changed

Added:
- `migrations/postgres_schema_migrations_ledger_v1.sql`
- `migrations/postgres_migration_manifest_v1.json`
- `tests/test_postgres_migration_ledger_schema.py`
- `docs/generation-g376-postgres-migration-ledger-ddl-and-g374-manifest-report.md`

The G374 migration artifact was not modified.
