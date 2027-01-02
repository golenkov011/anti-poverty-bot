# SQLite migration artifact checksum manifest

- Artifact: `migrations/sqlite_reminder_source_revisions_v2.sql`
- Migration key: `20261230_002_reminder_source_revisions`
- Schema transition: `1 -> 2`
- Algorithm: SHA-256.
- Byte contract: exact UTF-8 bytes, no BOM, LF line endings; no runtime normalization.
- Digest: `c0bd42734836ece09e6f8300344768710092373ace9677cdcf1844e839b5dd1e`

This manifest entry pins the exact immutable SQL artifact bytes. It is not a migration receipt and does not claim that the artifact was executed, applied, validated against a target database, or proven atomic. The future migration runner must independently verify the digest and write its successful receipt transactionally. No database was accessed.
