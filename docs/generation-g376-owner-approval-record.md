# G376 — Owner approval receipt

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21

The owner confirmed approval of the G376 immutable design artifacts and proposed G374 migration identity.

## Approved immutable artifacts

- Ledger DDL: `migrations/postgres_schema_migrations_ledger_v1.sql`
- Ledger DDL raw-byte SHA-256: `ac49351b99cda9a74553dbad79a5a3b3643997a318381367b9dcdc70d3046a57`
- G374 key: `g374_user_authorization_fence`
- G374 expected predecessor version: `0`
- G374 resulting schema version: `1`
- G374 SQL raw-byte SHA-256: `e1bba4f729146cb9c05fa682cc42da7cd5902000f645abac383b25b438fa939f`

Both hashes were independently recalculated from the exact UTF-8 repository file contents. Both artifacts have no BOM, use LF line endings and end with LF. The ledger artifact is 2,632 bytes; the G374 artifact is 2,882 bytes.

## Approval boundary

This approval accepts the exact source-controlled DDL and the G374 key/version/checksum identity as immutable design inputs. It does NOT authorize:

- inspecting or connecting to any database;
- bootstrapping the migration ledger;
- executing either SQL artifact;
- seeding Authorization Fence rows;
- implementing or running the migration runner;
- PostgreSQL integration testing against a live target;
- production configuration, merge, PR or deployment.

Those actions remain separate approval gates. The manifest status is updated to `APPROVED_DESIGN_ONLY_NOT_AUTHORIZED_FOR_EXECUTION`.
