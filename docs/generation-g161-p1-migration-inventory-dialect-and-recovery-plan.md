# G161 — P1 migration inventory, dialect and recovery plan

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: documentation and static planning only.

## 1. Purpose

This packet converts G128, G129 and G158 into a migration execution plan for the ExternalOperation P1 schema. It defines inventory, migration ordering, SQLite/PostgreSQL dialect boundaries, preflight, verification, rollback and recovery evidence.

It does not authorize writing migration source/DDL, running migrations, inspecting or changing Neon/production databases, creating backups, changing application startup, running tests/compile/Actions, calling Telegram, deploying, merging or changing PR workflow.

## 2. Migration ownership and non-goals

- Migration is owned by the ExternalOperation bounded context.
- It is a versioned additive migration, not an extension of init_commercial_db() or request-startup initializers.
- The migration must not rewrite existing payment rows, subscription rows, inbox events, user records, diagnostic history or consent records.
- The migration must not copy Infrlo SQLite data into Neon.
- No migration is run against the production branch as part of this design.
- The migration does not enable STORAGE_BACKEND=postgres or change production storage routing.
- Existing payment flows remain on their current storage path until a separately approved integration and release plan is complete.

## 3. Source-of-truth inventory

Before authoring DDL, capture a read-only inventory from the exact working branch and later, only under separate approval, from each target database.

### 3.1 Repository inventory

Record:
- current schema version markers and migration mechanism;
- startup initializers and every DDL statement they execute;
- all SQLite and PostgreSQL connection constructors;
- foreign-key settings and transaction behavior;
- existing UUID representation conventions;
- timestamp representation and timezone rules;
- index naming conventions;
- migration checksum/receipt patterns, if any;
- exact P0 DTO enums and version constants;
- repository methods and their required unique keys;
- current payment_user_locks key and lock acquisition semantics;
- all callsites that could touch ExternalOperation rows.

Do not infer deployed schema from Python CREATE TABLE statements alone.

### 3.2 Database inventory (future separately approved work)

For each database environment, collect only:
- engine/version;
- schema/database identity (non-secret);
- table/index/constraint names and definitions;
- migration ledger rows and checksums;
- row counts for any pre-existing target tables;
- transaction isolation and connection-pooling constraints relevant to migration;
- backup/restore capability and timestamp;
- unresolved operation count, if migration is a later upgrade.

Never retrieve or display connection strings, credentials, BOT_TOKEN, API keys or raw user/payment data.

Production and test databases must be treated as separate targets. No database inspection is authorized by this document.

## 4. Proposed migration inventory

The logical objects from G158 are grouped as follows. Exact SQL types and syntax must be finalized against the actual SQLite/PostgreSQL support matrix before implementation.

### M161-01 external_operations

Purpose: canonical durable operation state.

Required logical fields:
- operation_id;
- domain;
- operation_type;
- provider;
- nullable user_id and generation_id according to domain invariants;
- fingerprint and fingerprint_schema_version;
- workflow_id;
- status;
- attempt_count and fencing_version;
- lease_owner, lease_token, lease_expires_at;
- created_at, updated_at, completed_at.

Constraints:
- primary key operation_id;
- domain/status enumerations or equivalent CHECK constraints;
- PAYMENT requires user_id, forbids generation_id;
- PRODUCT requires user_id and generation_id;
- OPERATIONAL user_id/generation_id both null or both present;
- CLAIMED/RUNNING require all lease fields;
- non-leased states clear lease fields;
- SUCCEEDED requires completed_at; other states clear it;
- nonnegative attempt_count/fencing_version;
- bounded field lengths.

### M161-02 external_operation_identity_aliases

Purpose: stable identity lookup across versioned HMAC keys.

Required logical fields:
- alias_id;
- operation_id FK;
- domain, user_id, provider, operation_type;
- external_reference_hash;
- reference_algorithm_version;
- reference_key_version;
- created_at;
- optional retired_at only if a future rotation/retention policy approves it.

Unique key:
(domain, user_id, provider, operation_type, reference_algorithm_version, reference_key_version, external_reference_hash).

Constraints:
- FK to external_operations;
- alias is immutable after creation;
- unique alias cannot point to two operations;
- deterministic alias insertion order;
- no automatic retirement or deletion until key-rotation and retention rules are approved.

### M161-03 external_operation_audit_events

Purpose: append-only transition evidence during approved retention.

Fields:
- event_id;
- operation_id FK;
- domain;
- action_code;
- prior_status;
- resulting_status;
- actor_ref_hash;
- evidence_ref_hash;
- created_at.

No raw provider identifiers, user content, secrets or free-form exception messages. UPDATE/DELETE behavior and retention must not be implemented until G34/O-113 approvals define the legal policy. An indefinite retention policy is not assumed.

### M161-04 external_operation_notifications

Purpose: durable idempotent outbox for notifications explicitly required by operation transitions.

Fields:
- notification_id;
- operation_id FK;
- notification_kind;
- recipient_ref_hash;
- template_key;
- created_at;
- delivered_at;
- delivery_unknown.

Unique key: (operation_id, notification_kind).

Do not create notification rows merely because a provider call happened. Each notification kind must have a defined user-facing purpose and idempotent delivery policy. Payment capabilities must not gain broad outbox administration.

### M161-05 migration/readiness ledger

Purpose: record applied migration identity and verified schema contract.

Fields:
- migration_key;
- checksum;
- schema_context;
- schema_version;
- applied_at;
- opaque_receipt_id;
- execution_state.

A ledger row marked applied is insufficient by itself for READY. Readiness must inspect the actual tables, columns, indexes and constraints and compare them to the expected contract.

## 5. Dialect design requirements

### 5.1 SQLite

- Use the repository's supported SQLite runtime and explicit transaction behavior.
- Enable and verify foreign-key enforcement on every migration/application connection.
- Use BEGIN IMMEDIATE where the migration or write adapter requires exclusive writer serialization.
- Do not depend on PostgreSQL-only syntax, partial-index semantics or implicit type coercion without a tested equivalent.
- Represent UUIDs and timestamps consistently with existing repository conventions.
- Add indexes/constraints using SQLite-supported DDL; if a CHECK/constraint requires table rebuild, design a copy-validate-swap procedure with an explicit recovery point.
- Do not disable foreign keys casually during rebuild; if SQLite requires a controlled procedure, validate all foreign keys before considering migration successful.
- No startup auto-migration.

### 5.2 PostgreSQL

- Use explicit schema-qualified objects where the repository convention requires them.
- Use native UUID where supported by the established code path; do not mix UUID text and native UUID without an adapter contract.
- Use timestamptz semantics for UTC instants if consistent with the project's established timestamp handling.
- Use named constraints and indexes with deterministic names.
- Use transactional DDL where supported; record migration receipt only in the same successful migration transaction.
- Do not rely on session-level state incompatible with the selected connection pooler.
- Do not alter Neon branch, compute, connection string or pooling configuration as part of this migration design.

### 5.3 Parity rules

The same logical invariants must be enforced on both backends. A dialect-specific workaround is acceptable only if the acceptance suite proves equivalent persisted behavior.

Do not define success as “DDL executed without exception”. Verify:
- columns and nullability;
- primary/foreign keys;
- unique indexes;
- CHECK constraints or equivalent enforcement;
- index column order;
- migration checksum and version;
- readiness query results;
- transaction rollback behavior.

## 6. Dependency and migration order

Recommended sequence:

1. M161-00 — preflight inventory and freeze expected schema manifest.
2. M161-01 — create external_operations.
3. M161-02 — create identity_aliases and unique lookup index.
4. M161-03 — create audit_events and operation/time lookup indexes.
5. M161-04 — create notifications outbox only if its notification use cases and capability boundary are approved; otherwise keep it out of the first physical migration rather than creating an unused table.
6. M161-05 — create migration/readiness ledger or extend an already approved migration ledger without changing its semantics.
7. M161-06 — verify schema objects and constraints from a read-only connection.
8. M161-07 — write the applied receipt only after full schema verification succeeds.
9. M161-08 — run isolated SQLite/PostgreSQL adapter acceptance tests against non-production disposable/test databases after separate authorization.

Dependency notes:
- external_operations precedes aliases, audit and outbox due foreign keys.
- operation row and alias rows must be created atomically by repository operations.
- audit row creation is part of every accepted state transition.
- outbox is optional until exact notification use cases are approved.
- readiness ledger must not make an incomplete schema appear READY.
- No data backfill is required for the initial additive schema if no ExternalOperation runtime data exists. If any target already contains such rows, stop and produce a separate backfill/recovery plan.

## 7. Preflight stop conditions

Stop before any DDL if any condition holds:

- target environment or branch identity is uncertain;
- schema inventory differs from the reviewed manifest;
- an object with the target name already exists but its checksum/definition is not exactly expected;
- migration checksum differs from the reviewed artifact;
- foreign-key enforcement cannot be confirmed;
- database version/dialect does not support required constraints;
- connection pool behavior is incompatible with transaction assumptions;
- no verified backup/restore point exists for a non-disposable target;
- migration lock cannot be acquired safely;
- there are existing operation rows or aliases not covered by the migration;
- G34/O-113 decisions block audit semantics or retention;
- provider amount/reference semantics are still needed by the intended integration slice;
- any unresolved payment operation could be affected by the rollout;
- migration would require modifying existing payment data or startup behavior.

A stop is a safe result, not a migration failure to work around.

## 8. Checksum, idempotency and execution receipt

Each migration artifact has:
- stable migration_key;
- immutable content checksum;
- expected schema_context;
- expected schema_version;
- deterministic object manifest.

Execution rules:
- same key + same checksum + verified objects = already applied;
- same key + different checksum = hard stop;
- target objects exist without a matching verified ledger receipt = inspect and reconcile manually; never silently mark applied;
- partial migration = recovery procedure, not automatic blind rerun;
- receipt is written only after every expected object and constraint is verified;
- a failed migration must not leave a success receipt.

The migration runner must use a dedicated migration connection and never be callable by request handlers or bot startup.

## 9. Backup and recovery plan

Before a non-disposable target is modified, a separately authorized operator must:
1. identify exact target branch/database;
2. capture a verified backup or provider-supported restore point;
3. record backup/restore-point identifier and timestamp (not credentials);
4. verify that restore is available and the target can be isolated;
5. freeze concurrent schema changes for the migration window.

Recovery options:
- If migration fails before commit and DDL is transactional, rollback and verify no target objects were committed.
- If SQLite table rebuild is interrupted, restore from the verified backup or complete a specifically reviewed recovery script; do not improvise.
- If DDL partially persists, compare actual objects to the manifest and use a reviewed repair/rollback plan.
- Never drop or overwrite objects merely because their names match.
- Never delete operation/audit/payment rows to make readiness pass.
- Do not reverse a successful additive migration automatically if application code may already have written rows.
- If any operation rows exist, preserve them and design a forward repair; no destructive rollback.

The initial migration should be additive and empty-table only. A rollback is schema recovery, not data erasure.

## 10. Post-migration verification

Read-only verification must report:
- exact environment/branch identity without secrets;
- engine/version;
- migration key/checksum/version;
- all expected table definitions;
- all required indexes and unique constraints;
- all foreign keys and CHECK constraints;
- FK enforcement status on SQLite;
- row counts (only aggregate counts);
- readiness report per component;
- no unexpected schema objects;
- no partial or duplicate aliases;
- no unresolved migration state.

READY requires every required component and exact version match. Missing object, unexpected checksum, constraint mismatch or incomplete receipt means NOT_READY.

Do not perform a write-based smoke test against production as part of readiness. Runtime acceptance belongs in separately authorized isolated test environments.

## 11. Acceptance matrix (proposed, not executed)

- G161-M01 Wrong target identity stops before DDL.
- G161-M02 Changed checksum for existing migration key stops.
- G161-M03 Existing object without verified receipt stops for manual reconciliation.
- G161-M04 Foreign-key enforcement absent stops SQLite migration.
- G161-M05 Duplicate identity alias violates unique constraint on both backends.
- G161-M06 PAYMENT domain cannot store generation_id.
- G161-M07 PRODUCT domain requires generation_id.
- G161-M08 OPERATIONAL paired-null invariant is enforced.
- G161-M09 Leased state requires owner/token/expiry.
- G161-M10 Non-leased state clears lease fields.
- G161-M11 SUCCEEDED requires completed_at.
- G161-M12 Audit insert failure rolls back operation state.
- G161-M13 Alias insert conflict does not create second operation.
- G161-M14 Migration receipt absent after partial failure.
- G161-M15 Same checksum and verified schema is idempotent.
- G161-M16 Same migration key with changed checksum is rejected.
- G161-M17 SQLite and PostgreSQL expose equivalent constraints/outcomes.
- G161-M18 Readiness detects missing index.
- G161-M19 Readiness detects altered constraint.
- G161-M20 Readiness is read-only and cannot mutate schema or rows.
- G161-M21 Backup/restore identifier is recorded before non-disposable migration.
- G161-M22 Existing operation rows prevent empty-schema migration assumptions.
- G161-M23 G34/O-113 retention blockers prevent audit retention activation.
- G161-M24 No startup initializer runs the migration.

No tests were authored or run in this generation.

## 12. Owner/legal and release gates

Still unresolved:
- G34 lifecycle/state-machine approval.
- O-113-01..10 legal/retention decisions.
- approved audit retention duration, deletion exceptions and user-rights handling.
- whether the outbox table is needed in the first physical migration.
- exact provider refund amount/sign/currency semantics.
- recurring subscription original-charge reference semantics.
- migration runner ownership and authorized operator process.

These are stop gates where applicable, not items to assume.

## 13. Current status

- G158 physical schema/transaction target: documented.
- G159 payment workflow mapping: documented.
- G160 trusted evidence/proof boundary: documented separately.
- G161 migration inventory and recovery plan: this document.
- Actual migration source/DDL: not created.
- Database inspection, backup, migration execution: not performed.
- SQLite/PostgreSQL adapters and parity tests: not implemented/run.
- Production/payment readiness: NOT ESTABLISHED.

No source, test, schema, database, Telegram, production, deployment, merge or PR workflow changes were made.
