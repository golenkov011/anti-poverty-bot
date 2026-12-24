# G317 — approved G316 SQLite DDL authoring and artifact record

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Decision source: G316, blob SHA 4d5ff022ea762a321f4af4d76e85a7475fa01d3c
Owner response: “A”
Interpretation: approval of G316 §15 option A, bounded DDL authoring only.

## 1. Approved scope

The owner approved preparation of the one immutable, single-file SQLite migration artifact enumerated by G316, together with non-executable review notes and an exact-byte SHA-256 checksum manifest.

The approved authoring boundary is limited to:
- six tables: `schema_migrations` and the five O300 domain tables;
- the row-local constraints and three restrictive foreign-key relationships listed in G316;
- ten secondary indexes, preserving G301 order and G314 naming/predicate policy;
- four immutability triggers on `schema_migrations` and `external_operation_audit_events`;
- one exact-byte checksum manifest and this decision/artifact record.

No extra schema object, field, index, trigger, data migration, bootstrap statement or policy choice is authorized by this approval.

## 2. Authored artifacts

1. SQL artifact: `migrations/sqlite_external_operation_schema_v1.sql`
   - Git blob SHA: `595e2cf9d5819cd241e8cb9de8fdf0a53b279624`
   - Commit that created artifact: `b3b06238434a1d863550dbacc7bbe3618354e45f`
   - 318 lines.
2. Checksum manifest: `migrations/sqlite_external_operation_schema_v1.sha256.md`
   - Git blob SHA: `619d4999d51d1307ab65424175bf989a32daeaec`
   - Commit that created manifest: `27b3cb70173a54c12f0f9afdad0487b19d83453b`
   - SHA-256 of exact SQL artifact bytes (UTF-8, no BOM, LF): `611ecd2774083065c4eacace61c2417867bfc85e733bf009a573320bfabf5835`

The SHA-256 implementation used to produce the manifest was checked against the standard SHA-256 test vector for the input `abc`. The artifact was then re-fetched from the target branch and its digest recomputed; the resulting digest matched the manifest.

## 3. Static structural review

A read-only textual inspection of the re-fetched SQL artifact confirmed:
- exactly six `CREATE TABLE` statements;
- exactly ten `CREATE INDEX` statements;
- exactly four `CREATE TRIGGER` statements;
- exactly three child foreign keys, each with ON DELETE RESTRICT and ON UPDATE RESTRICT;
- exactly two partial-index predicates: workflow_id IS NOT NULL and generation_id IS NOT NULL;
- no INSERT, UPDATE, DELETE or REPLACE statements;
- no PRAGMA statements;
- no explicit transaction-control statements;
- no legacy user/payment table definitions.

The four `BEGIN` keywords are the bodies of the four SQLite trigger definitions, not migration transaction-control statements.

This is static text inspection only. It does not establish SQL parser acceptance, runtime compatibility, constraint behavior, transaction atomicity, query-plan quality or target-database readiness.

## 4. Explicit unresolved items retained

The artifacts intentionally do not settle:
- migration_key exact slug grammar or assign a permanent migration key;
- actual SQLite target version and runtime compatibility (the artifact declares a feature floor of SQLite 3.8.0 for partial indexes; target verification is absent);
- canonical UUID/timestamp parsing, which remains adapter responsibility;
- migration runner, lock, backup/restore and uncertain-commit recovery;
- schema fingerprint and supported-version allowlist;
- fence bootstrap population and data reconciliation (G304 remains BLOCKED);
- legal retention, deletion, hold and access policy;
- HMAC key lifecycle;
- notification delivery transition policy;
- actual target query plans/cardinalities;
- PostgreSQL parity.

## 5. Permission boundary

The owner’s “A” authorizes authoring of the artifacts in §2 only. It does NOT authorize:
- executing, applying or validating the SQL against any database;
- opening, reading, copying, inspecting or writing any SQLite, PostgreSQL, Neon, Infrlo or production database;
- creating or implementing a migration runner, adapter, repository, trigger capability or runtime wiring;
- source-code, test, schema or runtime changes beyond the single SQL artifact;
- test authoring or execution, compilation or GitHub Actions;
- Telegram/provider calls, billing or payment operations;
- production configuration changes, deployment, merge or PR workflow changes.

G304 remains BLOCKED. No database access, SQL execution, tests, compilation, Actions, runtime/provider operation, deployment, merge or production operation was performed.

## 6. Next safe step

The SQL artifact and checksum manifest are authored and recorded. Before any database inspection or execution, the owner must separately approve a read-only offline-target inspection scope and resolve the remaining prerequisites. Applying the migration, implementing the runner/adapters and testing each require their own explicit approvals.
