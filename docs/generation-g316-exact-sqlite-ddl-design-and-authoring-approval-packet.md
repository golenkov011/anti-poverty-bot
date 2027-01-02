# G316 — exact SQLite DDL design and authoring approval packet

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation-only physical design and scoped owner approval request
Status: design packet only; no executable SQL, migration payload or runner authored

## 1. Purpose and authority

G316 consolidates the approved O300 logical schema and O308/O310/O314 physical decisions into one proposed SQLite DDL inventory. It is intended to let the owner decide whether the next narrowly scoped step may author an immutable SQL migration artifact.

G316 is not executable SQL. It contains no SQL statements, no trigger bodies, no migration code and no runnable pseudocode. It does not assert that a target database has been inspected or that the proposed schema has been tested.

Reviewed source baseline on this branch:
- G301, `d1e2c09d87d7afe4f1e316b7fc160a3f0afc0b09`;
- G313, `a4dbfe9be4151641053fd11d8d05f110b61a2657`;
- G314, `5370eef0ba0f85bc9ae2afe02b689b2628945ab3`;
- G315, `fd5e728fce0005d8c4b2f26fd6ee3fc14d6d0d4a`;
- G306, `c93fbb36190928bdec3a38d72073562d8334f5f8`.

The packet carries forward, without reopening:
- O300-01..08: five domain tables and their logical contracts;
- O308-01 Option A: no added timestamp chronology constraints for operation or notification timestamps;
- O308-02 Option A and O310-01..05: separate immutable migration ledger, stable migration identity, exact-artifact-byte SHA-256, monotonic resulting schema version and fail-closed history handling;
- O314-01..07 as recorded in G315.

## 2. Target assumptions and limits

### 2.1 Proposed target

- Database engine: SQLite.
- Schema scope: exactly five O300 domain tables plus one platform migration-ledger table.
- Domain tables: `external_operations`, `external_operation_identity_aliases`, `external_operation_audit_events`, `external_operation_notifications`, `user_authorization_fences`.
- Ledger: `schema_migrations`; it is platform metadata, not a sixth O300 domain table.
- Text encoding: UTF-8; canonical UUID, digest and timestamp representations follow G301/G315.
- All related mutations are intended to share one manager-owned physical connection and one transaction; foreign-key enforcement must be enabled and verified by the future session boundary.
- No legacy-table foreign keys are assumed. In particular, `user_authorization_fences.user_id` has no FK to legacy user tables.

### 2.2 Target facts not established

The exact SQLite library version, compile options, target database file, journal/WAL mode, existing schema, existing data, cardinalities, query plans, backup/restore procedure and transaction behavior are UNKNOWN. No offline SQLite copy is available; G304 remains BLOCKED.

Therefore this packet does not certify compatibility with a particular live file. The proposed artifact, if separately authorized, must declare a minimum supported SQLite version and feature requirements explicitly; those values must be selected and justified during DDL authoring, not guessed here.

Production SQLite, Infrlo and Neon production are not valid substitutes for the missing offline copy and must not be accessed.

## 3. Complete object inventory

The proposed first schema transition contains:
1. One table: `schema_migrations`.
2. Five O300 domain tables listed in §2.1.
3. Three foreign-key relationships from aliases, audit events and notifications to `external_operations`.
4. The primary-key, composite-key and unique constraints enumerated below.
5. Row-local CHECK constraints enumerated below.
6. Ten secondary indexes enumerated in §9, in addition to table primary/unique indexes.
7. Four immutability triggers: UPDATE and DELETE rejection on `schema_migrations`, and UPDATE and DELETE rejection on `external_operation_audit_events`.
8. No triggers on notification delivery fields, operation rows, aliases or authorization fences in this design.

No additional tables, indexes, columns, views, generated columns, virtual tables, cleanup jobs or triggers are proposed.

## 4. Migration ledger: schema_migrations

### 4.1 Columns and key declarations

| Column | Proposed SQLite declaration class | Required rule |
|---|---|---|
| migration_key | TEXT NOT NULL PRIMARY KEY | Stable, never-reused migration identity. Approved format family: `YYYYMMDD_NNN_short_slug`; exact slug length/grammar remains open. |
| checksum | TEXT NOT NULL | Exactly 64 lowercase hexadecimal characters; SHA-256 of exact immutable artifact bytes under O310-02. No UNIQUE constraint. |
| applied_at | TEXT NOT NULL | Canonical UTC RFC 3339 timestamp, exactly six fractional digits and trailing Z; successful receipt commit time. |
| schema_version | INTEGER NOT NULL UNIQUE | Resulting logical schema version; positive and within SQLite signed 64-bit range. |

### 4.2 Ledger row-local constraints and external validation

Proposed row-local enforcement:
- `checksum` has exactly 64 characters and contains only lowercase hexadecimal characters.
- `schema_version` is at least 1 and no greater than 9223372036854775807.
- All four columns are NOT NULL.
- `migration_key` is the primary key; `schema_version` is separately UNIQUE.
- No uniqueness is imposed on `checksum`.
- No `from_schema_version` or `to_schema_version` columns are added.

The adapter/runner must validate the exact migration-key grammar and canonical `applied_at` timestamp. Exact migration-key slug maximum and grammar beyond the approved format family remain unresolved. Exact supported-version allowlist is a runner policy, not a guessed CHECK list.

### 4.3 Ledger history invariants (runner responsibility)

The ledger constraints alone do not prove history continuity. A future runner must validate:
- the first successful transition is 0 to 1;
- each immutable artifact declares exactly one transition with to-version = from-version + 1;
- applied receipts form one continuous chain from version 0;
- one resulting schema version maps to one receipt;
- a migration key cannot be accepted with a different checksum;
- unknown keys/checksums, missing/duplicate/skipped/regressing receipts and unsupported current versions fail closed;
- a receipt is written only as part of the successful approved migration transition.

The exact schema fingerprint, supported-version allowlist, lock strategy, backup/restore protocol and uncertain-commit recovery remain open. No runner behavior is implemented or authorized here.

## 5. Domain table: external_operations

Proposed columns, in this order:

| # | Column | SQLite type | Nullability and row-local rule |
|---:|---|---|---|
| 1 | operation_id | TEXT | NOT NULL PRIMARY KEY; canonical UUID validated by adapter. |
| 2 | domain | TEXT | NOT NULL; one of product, payment, operational. |
| 3 | operation_type | TEXT | NOT NULL; length 1..100; trimmed canonical string. |
| 4 | provider | TEXT | NOT NULL; length 1..80; trimmed canonical string. |
| 5 | user_id | INTEGER | Nullable only for global operational scope; otherwise positive; PRODUCT/PAYMENT require positive. |
| 6 | generation_id | TEXT | Nullable canonical UUID; PRODUCT requires it; PAYMENT forbids it; OPERATIONAL pairs it with user_id. |
| 7 | external_reference_hash | TEXT | Nullable except PAYMENT; when present exactly 64 lowercase hex characters. |
| 8 | reference_algorithm_version | TEXT | Nullable iff digest is absent; when present length 1..40. |
| 9 | reference_key_version | TEXT | Nullable iff digest is absent; when present length 1..80. |
| 10 | fingerprint_hash | TEXT | NOT NULL; exactly 64 lowercase hex characters. |
| 11 | fingerprint_schema_version | INTEGER | NOT NULL; range 1..9223372036854775807. |
| 12 | workflow_id | TEXT | Nullable canonical UUID; correlation only, not identity. |
| 13 | status | TEXT | NOT NULL; exact set: prepared, claimed, running, succeeded, retryable_failure, unknown, needs_review, cancelled. |
| 14 | attempt_count | INTEGER | NOT NULL; range 0..9223372036854775807. |
| 15 | fencing_version | INTEGER | NOT NULL; range 0..9223372036854775807. |
| 16 | lease_owner | TEXT | Nullable; when present non-empty and at most 128 characters. |
| 17 | lease_token | TEXT | Nullable canonical UUID. |
| 18 | lease_expires_at | TEXT | Nullable canonical UTC timestamp. |
| 19 | created_at | TEXT | NOT NULL canonical UTC; record.created_at. |
| 20 | envelope_created_at | TEXT | NOT NULL canonical UTC; envelope.created_at; independent from created_at. |
| 21 | updated_at | TEXT | NOT NULL canonical UTC. |
| 22 | completed_at | TEXT | Nullable canonical UTC; required only for SUCCEEDED. |

Required row-local CHECK groups:
- Domain and status are restricted to the exact enumerations above.
- operation_type and provider are non-empty, trimmed, within their respective bounds.
- user_id is NULL or positive; PRODUCT and PAYMENT require it.
- PRODUCT requires generation_id; PAYMENT requires generation_id to be NULL; OPERATIONAL requires user_id and generation_id to be both NULL or both non-NULL.
- external_reference_hash, reference_algorithm_version and reference_key_version are all NULL or all non-NULL; PAYMENT requires all three.
- fingerprint_schema_version is positive; attempt_count and fencing_version are non-negative signed-64-bit values.
- CLAIMED/RUNNING require lease_owner, lease_token and lease_expires_at all present; all other statuses require all three NULL.
- lease_owner, when present, is non-empty and at most 128 characters.
- SUCCEEDED requires completed_at; every other status requires completed_at NULL.
- digest fields use lowercase hexadecimal shape and exact length.

Adapter validation remains mandatory for canonical UUID and full timestamp parsing/serialization, and for rejecting malformed stored values rather than normalizing them silently.

Explicit exclusions: no equality between created_at and envelope_created_at; no updated_at >= created_at; no completed_at >= created_at; no lease_expires_at chronology rule; no additional cross-row constraints embedded as row-local CHECKs.

## 6. Domain table: external_operation_identity_aliases

Proposed columns, in this order:

| # | Column | SQLite type | Nullability and rule |
|---:|---|---|---|
| 1 | domain | TEXT | NOT NULL; exact domain enum. |
| 2 | user_id | INTEGER | NOT NULL; positive. |
| 3 | provider | TEXT | NOT NULL; length 1..80. |
| 4 | operation_type | TEXT | NOT NULL; length 1..100. |
| 5 | external_reference_hash | TEXT | NOT NULL; 64 lowercase hexadecimal characters. |
| 6 | reference_algorithm_version | TEXT | NOT NULL; length 1..40; supported algorithm value validated by contract. |
| 7 | reference_key_version | TEXT | NOT NULL; length 1..80. |
| 8 | operation_id | TEXT | NOT NULL; FK to external_operations.operation_id. |
| 9 | created_at | TEXT | NOT NULL canonical UTC timestamp. |

Key and FK:
- Composite PRIMARY KEY in exactly this order: domain, user_id, provider, operation_type, external_reference_hash, reference_algorithm_version, reference_key_version.
- operation_id references external_operations.operation_id.
- ON DELETE RESTRICT and ON UPDATE RESTRICT.
- No redundant UNIQUE constraint duplicates the composite primary key.

Repository/domain checks (not cross-row SQL CHECKs):
- alias domain, user_id, provider and operation_type equal the parent operation envelope;
- one alias never maps to a different operation;
- initial envelope digest alias is inserted atomically with its operation;
- a uniqueness conflict is resolved by comparing immutable fingerprint and workflow correlation; it never remaps or silently updates an operation.

## 7. Domain table: external_operation_audit_events

Proposed columns, in this order:

| # | Column | SQLite type | Nullability and rule |
|---:|---|---|---|
| 1 | event_id | TEXT | NOT NULL PRIMARY KEY; canonical UUID validated by adapter. |
| 2 | operation_id | TEXT | NOT NULL; FK to external_operations.operation_id. |
| 3 | domain | TEXT | NOT NULL; exact domain enum; must match parent operation domain. |
| 4 | action_code | TEXT | NOT NULL; length 1..80; trimmed canonical string. |
| 5 | prior_status | TEXT | Nullable; when present exact ExternalOperationStatus. |
| 6 | resulting_status | TEXT | NOT NULL; exact ExternalOperationStatus. |
| 7 | actor_ref_hash | TEXT | Nullable; when present 64 lowercase hexadecimal characters. |
| 8 | evidence_ref_hash | TEXT | Nullable; when present 64 lowercase hexadecimal characters. |
| 9 | created_at | TEXT | NOT NULL canonical UTC timestamp. |

Key and FK:
- event_id is the primary key.
- operation_id references external_operations.operation_id.
- ON DELETE RESTRICT and ON UPDATE RESTRICT.

Repository/domain responsibilities:
- event.domain equals the parent envelope domain;
- prior/resulting statuses match the permitted transition;
- audit insert and corresponding state mutation commit or roll back together;
- duplicate event_id with identical content may be idempotent; same event_id with different content is a hard conflict.

Immutability:
- Repository/capability surface exposes append/read only; no ordinary update/delete operation.
- Database-level triggers reject every UPDATE and DELETE against this table.
- Trigger names follow `trg_external_operation_audit_events_immutable_before_update` and `trg_external_operation_audit_events_immutable_before_delete`.
- Trigger definitions are included in the future immutable migration artifact and its checksum.
- No retention period or automatic purge is specified. Legal retention, deletion, hold and access policy remain a separate unresolved decision.

## 8. Domain table: external_operation_notifications

Proposed columns, in this order:

| # | Column | SQLite type | Nullability and rule |
|---:|---|---|---|
| 1 | notification_id | TEXT | NOT NULL PRIMARY KEY; canonical UUID validated by adapter. |
| 2 | operation_id | TEXT | NOT NULL; FK to external_operations.operation_id. |
| 3 | notification_kind | TEXT | NOT NULL; length 1..80; trimmed canonical string. |
| 4 | recipient_ref_hash | TEXT | NOT NULL; exactly 64 lowercase hexadecimal characters. |
| 5 | template_key | TEXT | NOT NULL; length 1..100; trimmed canonical string. |
| 6 | created_at | TEXT | NOT NULL canonical UTC timestamp. |
| 7 | delivered_at | TEXT | Nullable canonical UTC timestamp. |
| 8 | delivery_unknown | INTEGER | NOT NULL; boolean 0 or 1. |

Key, FK and checks:
- notification_id is the primary key.
- UNIQUE(operation_id, notification_kind).
- operation_id references external_operations.operation_id with ON DELETE RESTRICT and ON UPDATE RESTRICT.
- delivery_unknown is restricted to 0 or 1.
- delivered_at may be non-NULL only when delivery_unknown = 0.

No notification immutability trigger is proposed. The allowed delivery-field transition policy remains unresolved and must not be invented by DDL authoring. No lease owner, retry count, next-attempt timestamp, raw recipient ID or second provider-effect lease is added. No delivered_at >= created_at check is permitted under O308-01.

## 9. Domain table: user_authorization_fences

Proposed columns, in this order:

| # | Column | SQLite type | Nullability and rule |
|---:|---|---|---|
| 1 | user_id | INTEGER | NOT NULL PRIMARY KEY; positive. |
| 2 | authorization_version | INTEGER | NOT NULL; range 0..9223372036854775807. |
| 3 | dispatch_blocked | INTEGER | NOT NULL; boolean 0 or 1. |
| 4 | reason | TEXT | Nullable; exact set privacy_revoke, ai_revoke, account_close, authorized_restore. |
| 5 | updated_at | TEXT | NOT NULL canonical UTC timestamp. |

Required row-local CHECK groups:
- authorization_version is within signed 64-bit range and non-negative.
- dispatch_blocked is 0 or 1.
- version 0 requires dispatch_blocked = 1 and reason IS NULL.
- version > 0 requires a non-NULL valid reason.
- authorized_restore requires dispatch_blocked = 0.
- privacy_revoke, ai_revoke and account_close require dispatch_blocked = 1.

No FK to legacy user tables is proposed. No implicit row creation is allowed in the lock/CAS path. Existing-user bootstrap, if ever separately authorized, creates only missing version-zero blocked rows and never overwrites or unblocks an existing fence. Fence transition is exact compare-and-swap on user_id plus expected authorization_version; missing/stale row and version exhaustion fail closed. Bootstrap population and target-data reconciliation remain blocked by G304.

## 10. Secondary index inventory and deterministic names

The following ten secondary indexes preserve G301 column order and G314 naming rules. Primary-key and UNIQUE backing indexes are not duplicated.

| # | Table | Exact ordered indexed columns | Predicate | Proposed name |
|---:|---|---|---|---|
| 1 | external_operations | status, lease_expires_at, updated_at, operation_id | none | idx_external_operations_status_lease_expires_at_updated_at_operation_id |
| 2 | external_operations | status, updated_at, operation_id | none | idx_external_operations_status_updated_at_operation_id |
| 3 | external_operations | domain, status, updated_at, operation_id | none | idx_external_operations_domain_status_updated_at_operation_id |
| 4 | external_operations | user_id, domain, created_at | none | idx_external_operations_user_id_domain_created_at |
| 5 | external_operations | workflow_id | workflow_id IS NOT NULL | idx_external_operations_workflow_id_where_workflow_id_not_null |
| 6 | external_operations | generation_id, domain, status | generation_id IS NOT NULL | idx_external_operations_generation_id_domain_status_where_generation_id_not_null |
| 7 | external_operation_identity_aliases | operation_id | none | idx_external_operation_identity_aliases_operation_id |
| 8 | external_operation_audit_events | operation_id, created_at, event_id | none | idx_external_operation_audit_events_operation_id_created_at_event_id |
| 9 | external_operation_audit_events | created_at, event_id | none | idx_external_operation_audit_events_created_at_event_id |
| 10 | external_operation_notifications | delivered_at, delivery_unknown, created_at | none | idx_external_operation_notifications_delivered_at_delivery_unknown_created_at |

No extra filters are added to the two partial indexes. Query-plan optimality and cardinality remain UNKNOWN until a separately approved representative offline target is available. The index inventory does not claim optimality and does not authorize extra indexes.

## 11. Immutability trigger inventory

Exactly four triggers are proposed:

| Table | Event | Proposed trigger name | Required behavior |
|---|---|---|---|
| schema_migrations | BEFORE UPDATE | trg_schema_migrations_immutable_before_update | Abort/reject every row update. |
| schema_migrations | BEFORE DELETE | trg_schema_migrations_immutable_before_delete | Abort/reject every row deletion. |
| external_operation_audit_events | BEFORE UPDATE | trg_external_operation_audit_events_immutable_before_update | Abort/reject every row update. |
| external_operation_audit_events | BEFORE DELETE | trg_external_operation_audit_events_immutable_before_delete | Abort/reject every row deletion. |

Trigger body syntax and error text will be authored only if the owner separately approves DDL authoring. Triggers must not auto-create, rewrite or delete migration receipts. No trigger is proposed for notifications because O314-04 explicitly did not decide notification delivery-field transition policy.

## 12. Cross-row, transactional and adapter invariants (not DDL CHECKs)

The following must remain outside row-local CHECK constraints and be enforced by future adapters/repositories/domain capabilities within the shared transaction:
- audit domain equals parent operation domain;
- alias scope fields equal the parent operation envelope;
- permitted status transitions and exact-CAS semantics;
- operation + alias + audit + notification atomic composition;
- AuthorizationFence version CAS and missing-row fail-closed behavior;
- immutable migration key/checksum/history validation and continuous schema-version chain;
- canonical UUID/timestamp parsing and serialization;
- exact artifact-byte checksum calculation;
- notification delivery transition policy, once separately decided.

No network I/O occurs inside the transaction. No provider effect is authorized by a database trigger.

## 13. Explicitly deferred or excluded

This design does not add:
- chronological CHECKs for updated_at, completed_at, delivered_at or lease_expires_at;
- extra columns to the five domain tables or migration ledger;
- notification scheduling/lease/retry fields;
- cascading FK actions;
- FK references from the fence table to legacy user tables;
- raw provider references, charge IDs, HMAC key material, secrets, prompts, financial answers, chat content or payload blobs;
- automatic fence creation, automatic unblocking, audit purge or receipt repair;
- schema fingerprint algorithm, migration runner, lock/backup/restore/uncertain-commit policy;
- PostgreSQL DDL or parity implementation.

## 14. Open gates before any migration can be applied

1. G304: acquire a safe offline SQLite copy through a separately approved process; inspect target schema/data read-only and aggregate-only.
2. Establish actual SQLite version/feature support, file identity, journal mode, integrity, backup/restore and writer-quiescence evidence.
3. Resolve the 24-table fence bootstrap inventory, nullable legacy recovery-confirmation ownership and aggregate reconciliation according to G306. No production or Neon database may substitute.
4. Decide legal retention, deletion, legal hold and access policy for fences/audit/payment-related evidence.
5. Resolve HMAC key ownership, storage, rotation, overlap and retirement policy.
6. Define schema fingerprint canonicalization and supported schema-version allowlist.
7. Prove first-migration DDL/DML transaction atomicity for the declared SQLite version and chosen migration packaging.
8. Define migration runner lock, backup/restore and uncertain-commit recovery.
9. Review actual query plans/cardinalities before claiming index effectiveness.
10. Obtain separate approvals for implementation, tests, test execution, compile, Actions, runtime integration and deployment.

G304 remains BLOCKED. None of these gates is represented as completed by this document.

## 15. Owner decision requested — narrowly scoped DDL authoring only

Please choose one:

**A. Approve bounded DDL authoring**

Authorize preparation of one immutable, single-file SQLite migration artifact containing only the six tables, constraints, ten secondary indexes and four triggers enumerated in G316, plus its non-executable review notes and exact-byte checksum manifest. Authoring must preserve all approved decisions and explicitly mark unresolved target-dependent validation as unverified. Any proposed deviation, additional object or policy choice must be returned for owner review rather than silently decided.

**B. Do not approve DDL authoring yet**

Continue documentation-only work and resolve the outstanding design/target gates first.

Even option A would authorize authoring only. It would NOT authorize:
- execution or application of the SQL/migration;
- opening, reading, writing, copying or inspecting any SQLite/PostgreSQL/Neon/Infrlo/production database;
- migration runner, adapter, repository, trigger capability or runtime implementation;
- source-code, test, schema or runtime changes outside the single reviewed artifact;
- test authoring or execution, compilation or GitHub Actions;
- Telegram/provider calls, billing or payment operations;
- production configuration changes, deployment, merge or PR workflow changes.

A later, separate owner approval would be required to inspect a safe offline SQLite copy, validate the artifact, implement the runner/adapters, author or execute tests, compile, apply a migration or change any runtime/production system.

## 16. Verification and non-actions

G316 is documentation-only. No SQL or migration payload was authored. No database was opened or queried. No SQLite/PostgreSQL/Neon/Infrlo/production access occurred. No source, test, schema or runtime file was changed. No tests, compile, Actions, Telegram/provider calls, deployment, merge or PR workflow operation was performed.

The next action depends on the owner's explicit choice in §15.
