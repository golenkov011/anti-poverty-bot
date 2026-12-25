# SQLite migration artifact checksum manifest

- Artifact: `migrations/sqlite_external_operation_schema_v1.sql`
- Proposed schema transition: `0 -> 1`
- Migration key: not assigned; exact key grammar remains unresolved.
- Algorithm: SHA-256.
- Byte contract: exact UTF-8 bytes, no BOM, LF line endings; no runtime normalization.
- Digest: `611ecd2774083065c4eacace61c2417867bfc85e733bf009a573320bfabf5835`
- Artifact commit: `b3b06238434a1d863550dbacc7bbe3618354e45f`

This manifest records the checksum of the exact immutable SQL artifact bytes. It is not a migration receipt and does not claim that the artifact was executed, applied, validated against a target database, or proven atomic. The future migration runner must independently verify the digest and write its successful receipt transactionally. No database was accessed.
