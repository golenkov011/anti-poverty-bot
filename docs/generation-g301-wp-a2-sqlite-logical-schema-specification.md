# G301 — WP-A2 SQLite logical schema specification

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: documentation/design only; derived from approved O300-01..08.

## 1. Scope and authority

This specification translates the approved five-table logical model into a concrete SQLite-first schema contract. It is based on the current domain types and repository Protocols, not on a live database inspection.

Authoritative inputs:
- G300 and owner approval of O300-01..08;
- \`external_operation.py\` (ExternalOperation domain model);
- \`external_operation_repository.py\` (repository/UoW contracts);
- \`user_authorization_fence.py\` (fence model and transition rules);
- \`transaction_uow.py\` and \`sqlite_transaction_session.py\` (transaction and capability boundaries).

`generation_models.py` fingerprint for `GenerationOperationFingerprint`: `d81ae490e2e7f8b9386bd45042cf7b33520f96e4`.

Current source fingerprints:
- G300: \`9a552f66835cfd448c3f31e75d74d78f20dc09e8\`
- \`external_operation.py\`: \`d7afd92a65e29467398a275a87151cdcceb94f18\`
- \`external_operation_repository.py\`: \`31341316a8b609f90304b8034ef9c4d74caeb3bd\`
- \`user_authorization_fence.py\`: \`c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a\`
- \`transaction_uow.py\`: \`eba13fe6c23536c163c6b1fdeb4efa266df6a330\`
- \`sqlite_transaction_session.py\`: \`356e84320c5a4256ce08023ee4183aed82ed3e31\`
- \`storage.py\`: \`c09a051b452123071991cea517d53b124185d91b\`
- \`commercial_storage.py\`: \`9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17\`

No source, test, schema, migration or database was changed or executed.

## 2. Global representation rules

1. Exactly five domain tables are defined here: \`external_operations\`, \`external_operation_identity_aliases\`, \`external_operation_audit_events\`, \`external_operation_notifications\`, and \`user_authorization_fences\`.
2. SQLite uses \`INTEGER\` for signed 64-bit integer values and booleans (0/1), \`TEXT\` for UUIDs, enum values, digests and timestamps.
3. UUID text is canonical lowercase hyphenated form. SHA-256/HMAC digest text is exactly 64 lowercase hexadecimal characters.
4. All timestamps are timezone-aware UTC instants serialized in one fixed-width RFC 3339 representation with six fractional digits and a trailing \`Z\`. The adapter must normalize before write and reject naive or noncanonical timestamps on read. Fixed-width UTC representation permits lexical ordering.
5. Enum values are the exact lowercase values in the Python StrEnum contracts; no free-form status strings.
6. No raw provider references/charge IDs, HMAC key material, secrets, payment payloads, AI prompts/answers, financial answers, chat content or free-text provider evidence are stored in these five tables.
7. No JSON blob is used to bypass typed columns, uniqueness, CAS or audit constraints.
8. All five tables are created only by a separately approved, versioned migration. Routine \`init_db()\`/\`init_commercial_db()\` must not create or alter them. Readiness is read-only and fails closed.
9. Every mutation involving operation, aliases, audit, notification and/or fence must use one manager-owned physical SQLite connection and one transaction. No repository method opens \`get_db()\`, commits independently or performs network I/O.
10. Foreign keys are enabled and verified by the existing SQLite session boundary before transaction use.

## 3. Table contract

### 3.1 external_operations

One durable row per logical provider-side effect.

| Column | SQLite type | Nullability / constraint | Domain source |
|---|---|---|---|
| operation_id | TEXT | PK; canonical UUID | envelope.operation_id |
| domain | TEXT | NOT NULL; product/payment/operational | envelope.domain |
| operation_type | TEXT | NOT NULL; length 1..100 | envelope.operation_type |
| provider | TEXT | NOT NULL; length 1..80 | envelope.provider |
| user_id | INTEGER | nullable only for global operational scope; if set > 0 | envelope.user_id |
| generation_id | TEXT | nullable; canonical UUID when set | envelope.generation_id |
| external_reference_hash | TEXT | nullable except PAYMENT; lowercase SHA-256 hex | envelope.external_reference_hash |
| reference_algorithm_version | TEXT | nullable iff digest absent; length 1..40 | envelope.reference_algorithm_version |
| reference_key_version | TEXT | nullable iff digest absent; length 1..80 | envelope.reference_key_version |
| fingerprint_hash | TEXT | NOT NULL; lowercase SHA-256 hex | envelope.fingerprint.value |
| fingerprint_schema_version | INTEGER | NOT NULL; 1..9223372036854775807 | envelope.fingerprint_schema_version |
| workflow_id | TEXT | nullable; canonical UUID; correlation only | envelope.workflow_id |
| status | TEXT | NOT NULL; exact ExternalOperationStatus | record.status |
| attempt_count | INTEGER | NOT NULL; 0..9223372036854775807 | record.attempt_count |
| fencing_version | INTEGER | NOT NULL; 0..9223372036854775807 | record.fencing_version |
| lease_owner | TEXT | nullable; 1..128 chars | record.lease_owner |
| lease_token | TEXT | nullable; canonical UUID | record.lease_token |
| lease_expires_at | TEXT | nullable; canonical UTC timestamp | record.lease_expires_at |
| created_at | TEXT | NOT NULL; canonical UTC timestamp | record.created_at |
| envelope_created_at | TEXT | NOT NULL; canonical UTC timestamp | envelope.created_at |
| updated_at | TEXT | NOT NULL; canonical UTC timestamp | record.updated_at |
| completed_at | TEXT | nullable; canonical UTC timestamp | record.completed_at |

Required CHECK invariants:
- \`domain\` is one of \`product\`, \`payment\`, \`operational\`.
- \`status\` is one of \`prepared\`, \`claimed\`, \`running\`, \`succeeded\`, \`retryable_failure\`, \`unknown\`, \`needs_review\`, \`cancelled\`.
- \`operation_type\` and \`provider\` are non-empty, trimmed canonical strings within their model bounds.
- \`user_id\` is NULL or positive. PRODUCT and PAYMENT require a positive \`user_id\`.
- PRODUCT requires \`generation_id\`; PAYMENT forbids \`generation_id\`; OPERATIONAL requires \`user_id\` and \`generation_id\` to be either both present or both absent.
- External-reference digest and its two version fields are either all NULL or all non-NULL. PAYMENT requires all three.
- \`fingerprint_schema_version >= 1\`; \`attempt_count is within SQLite signed 64-bit range 0..9223372036854775807\`; \`fencing_version >= 0\`.
- CLAIMED and RUNNING require all three lease fields; all other statuses require all three lease fields NULL.
- \`lease_owner\` when present is non-empty and at most 128 characters.
- SUCCEEDED requires \`completed_at\`; every other status requires \`completed_at IS NULL\`.
- All timestamp text is canonical UTC. The proposed chronological checks \`updated_at >= created_at\` and, when completed, \`completed_at >= created_at\` are stricter than the current Python model and remain unresolved until model/adapter validation is separately approved. The schema must store \`record.created_at\` and \`envelope.created_at\` independently; no equality between them is assumed.
- Digest columns are 64 lowercase hex characters; UUID columns use canonical UUID text.

The database can enforce length, nullability, enumerations, basic hex shape and state/lease consistency. Canonical UUID syntax and full timestamp parsing must also be validated by the adapter; SQLite CHECK expressions alone are not the sole validation boundary.

The operation row stores the envelope's original versioned digest when present. The aliases table is the authoritative set of all currently accepted identity aliases, including additional key-version aliases added during rotation. Alias registration never rewrites the immutable envelope.

### 3.2 external_operation_identity_aliases

One row per accepted versioned identity alias.

| Column | SQLite type | Nullability / constraint |
|---|---|---|
| domain | TEXT | NOT NULL; same domain enum |
| user_id | INTEGER | NOT NULL; > 0 |
| provider | TEXT | NOT NULL; 1..80 chars |
| operation_type | TEXT | NOT NULL; 1..100 chars |
| external_reference_hash | TEXT | NOT NULL; lowercase SHA-256 hex |
| reference_algorithm_version | TEXT | NOT NULL; 1..40 chars |
| reference_key_version | TEXT | NOT NULL; 1..80 chars |
| operation_id | TEXT | NOT NULL; FK to external_operations.operation_id |
| created_at | TEXT | NOT NULL; canonical UTC timestamp |

Primary key / uniqueness:
- composite PRIMARY KEY: \`(domain, user_id, provider, operation_type, external_reference_hash, reference_algorithm_version, reference_key_version)\`;
- index on \`operation_id\` for reverse lookup;
- optional uniqueness of exact alias row is already provided by the composite primary key.

The same alias can never map to another operation. Alias insertion, rotation and operation creation are in the same transaction. For every alias, the repository verifies exact equality of domain, user_id, provider and operation_type with the owning operation envelope. If the envelope has an initial external-reference digest, its matching versioned alias must be present in the alias table in that same transaction. On uniqueness conflict, the repository must load the existing mapping and compare immutable fingerprint and workflow correlation; it must never remap the alias or silently update an operation. A different fingerprint raises \`ExternalOperationIdentityConflict\`.

The digest algorithm version is currently the supported HMAC-SHA-256 version in the domain contract. The key version is explicit and bounded. Raw provider reference and reference-kind input are never persisted.

### 3.3 external_operation_audit_events

Append-only state/evidence audit.

| Column | SQLite type | Nullability / constraint |
|---|---|---|
| event_id | TEXT | PK; canonical UUID |
| operation_id | TEXT | NOT NULL; FK to external_operations |
| domain | TEXT | NOT NULL; exact domain enum |
| action_code | TEXT | NOT NULL; 1..80 chars |
| prior_status | TEXT | nullable; exact status enum |
| resulting_status | TEXT | NOT NULL; exact status enum |
| actor_ref_hash | TEXT | nullable; lowercase SHA-256 hex |
| evidence_ref_hash | TEXT | nullable; lowercase SHA-256 hex |
| created_at | TEXT | NOT NULL; canonical UTC timestamp |

Rules:
- Insert only; repository Protocol exposes append, not update/delete.
- Duplicate event_id with identical content may be treated idempotently; same event_id with different content is a hard conflict.
- Every state mutation and its audit event commit or roll back together.
- Audit rows are not deleted by ordinary operation cancellation or account deletion. Repository validation must require event.domain to equal the parent operation envelope domain and validate prior/resulting status against the exact transition. Legal retention, deletion, hold and access policy remain a separate unresolved gate; append-only is not indefinite retention.
- No raw evidence, user text, charge ID, prompt or financial answer is stored.

### 3.4 external_operation_notifications

Minimal typed outbox records; this table is not a provider-effect lease owner.

| Column | SQLite type | Nullability / constraint |
|---|---|---|
| notification_id | TEXT | PK; canonical UUID |
| operation_id | TEXT | NOT NULL; FK to external_operations |
| notification_kind | TEXT | NOT NULL; 1..80 chars |
| recipient_ref_hash | TEXT | NOT NULL; lowercase SHA-256 hex |
| template_key | TEXT | NOT NULL; 1..100 chars |
| created_at | TEXT | NOT NULL; canonical UTC timestamp |
| delivered_at | TEXT | nullable; canonical UTC timestamp |
| delivery_unknown | INTEGER | NOT NULL; 0 or 1 |

Required uniqueness: UNIQUE \`(operation_id, notification_kind)\`.

Checks:
- \`delivery_unknown IN (0,1)\`;
- \`delivered_at IS NULL OR delivery_unknown = 0\`;
- The proposed \`delivered_at >= created_at\` check is stricter than the current Python notification model and remains unresolved until model/adapter validation is separately approved.

The current typed contract has no notification lease, retry count, next-attempt timestamp or raw recipient ID. This schema must not invent a second delivery lease. A Telegram/provider side effect remains governed by ExternalOperation and the approved dispatch marker/fencing model. If a later worker design requires durable scheduling fields, that is a separately reviewed contract change, not an adapter-only addition.

### 3.5 user_authorization_fences

One durable authorization fence per user, independent of G34 lifecycle and payment records.

| Column | SQLite type | Nullability / constraint |
|---|---|---|
| user_id | INTEGER | PK; > 0 |
| authorization_version | INTEGER | NOT NULL; 0..2^63-1 |
| dispatch_blocked | INTEGER | NOT NULL; 0 or 1 |
| reason | TEXT | nullable; exact AuthorizationFenceReason |
| updated_at | TEXT | NOT NULL; canonical UTC timestamp |

Reason enum: \`privacy_revoke\`, \`ai_revoke\`, \`account_close\`, \`authorized_restore\`.

Checks exactly mirror \`UserAuthorizationFenceRecord\`:
- version 0 requires blocked=1 and reason NULL;
- version > 0 requires non-NULL reason;
- reason \`authorized_restore\` requires blocked=0;
- all other non-NULL reasons require blocked=1;
- version never exceeds signed 64-bit maximum.

The transition is a compare-and-swap update:
- predicate includes \`user_id\` and \`authorization_version = expected_version\`;
- update sets \`authorization_version = expected_version + 1\`, the reason, blocked state and updated timestamp;
- exactly one row must be affected; zero rows is a stale/missing fence conflict, never an implicit insert.
- version exhaustion fails closed.

A missing row is not authorized. \`lock_authorization_fence\` must not create a row. Existing users require an explicit blocked version-zero bootstrap before any protected dispatch can be enabled. The exhaustive population source for existing users is not yet proven; see section 8.

## 3.6 Timestamp and repository round-trip requirements

- Persist \`ExternalOperationEnvelope.created_at\` as \`envelope_created_at\` separately from \`ExternalOperationRecord.created_at\` as \`created_at\`; both are required for exact model reconstruction.
- Audit event \`domain\` must match the parent operation domain. Audit prior/resulting status must match the recorded transition; foreign keys alone do not prove this.
- Notification rows must reference the exact parent operation. The repository enforces parent-scope consistency inside the same transaction.
- Chronological ordering checks for operation and notification timestamps are stricter than the current Python model; they are proposals, not established domain invariants, pending separate approval of model/adapter validation.

## 4. Index plan

Required indexes, in addition to primary/composite unique keys:

| Table | Index | Purpose |
|---|---|---|
| external_operations | \`(status, lease_expires_at, updated_at, operation_id) for expired-lease recovery, plus (status, updated_at, operation_id) for due-operation scans\` | deterministic bounded due/recovery scan |
| external_operations | \`(domain, status, updated_at, operation_id)\` | domain-filtered unresolved scan |
| external_operations | \`(user_id, domain, created_at)\` | per-user operation history/lookup |
| external_operations | \`(workflow_id)\` where non-NULL | correlation lookup; not identity |
| external_operations | \`(generation_id, domain, status)\` where generation_id non-NULL | product-scope lookup |
| external_operation_identity_aliases | composite PK | canonical identity resolution |
| external_operation_identity_aliases | \`(operation_id)\` | alias list for one operation |
| external_operation_audit_events | \`(operation_id, created_at, event_id)\` | ordered per-operation audit |
| external_operation_audit_events | \`(created_at, event_id)\` | bounded retention/audit scan |
| external_operation_notifications | UNIQUE \`(operation_id, notification_kind)\` | idempotent enqueue |
| external_operation_notifications | \`(delivered_at, delivery_unknown, created_at)\` | pending/unknown outbox review |
| user_authorization_fences | PRIMARY KEY \`(user_id)\` | exact user fence lock/read/CAS |

All list methods remain bounded to 1..500 as the current repository contract requires. SQLite signed-64-bit bounds apply to every persisted integer counter/version even when the Python domain model only expresses a non-negative integer. Indexes do not authorize unbounded scans or automatic retry of UNKNOWN/NEEDS_REVIEW.

Before final DDL, query plans must be reviewed against the actual SQLite version and expected cardinalities. Indexes should be adjusted only with documented query evidence; no live DB inspection was performed here.

## 5. Atomic transaction recipes

These are logical recipes, not executable SQL and not a permission to implement them.

### 5.1 Prepare-or-get
1. Caller acquires required domain locks in approved order (for payment, AuthorizationFence first when required, then P via PaymentTransactionCapability).
2. Insert operation if absent.
3. Resolve/insert all versioned aliases.
4. On identity collision, load canonical operation and compare fingerprint/workflow ID.
5. Append creation/alias audit only for actual new state changes.
6. Commit once through TransactionManager.

### 5.2 Claim
- Exact-CAS current operation state and fencing version.
- Set CLAIMED, owner, fresh lease token, expiry, increment fencing version and attempt count according to the domain transition contract.
- Append audit in the same transaction.
- Require exactly one affected row; stale version/state returns conflict, not a second claim.

### 5.3 Invocation marker
- Exact-CAS CLAIMED + lease token + fencing version to RUNNING.
- Persist the durable invocation marker and audit.
- Commit before any Telegram/provider network call.
- No network call occurs inside the transaction.

### 5.4 Finalize
- Exact-CAS RUNNING + lease token + fencing version to the permitted terminal/retryable state.
- Clear lease fields when leaving CLAIMED/RUNNING.
- Append audit and enqueue any notification atomically.
- If commit outcome is unknown, do not replay the provider call; reconcile.

### 5.5 Expiry and reconciliation
- Expired CLAIMED may be released only with repository-issued durable proof that provider invocation never began.
- Expired RUNNING transitions to UNKNOWN, never directly to retryable.
- UNKNOWN is excluded from automatic due claims.
- Reconciliation requires verifier-issued complete authoritative evidence matching operation ID, provider, external-reference digest, exact amount/currency/recipient as applicable; persist evidence reference hash and transition in one transaction.
- Inconclusive evidence remains UNKNOWN/NEEDS_REVIEW.

### 5.6 Fence transition
- Fence row must already exist and be locked/serialized before domain lock acquisition.
- Apply exact expected-version CAS in the same transaction as the protected dispatch marker decision.
- Missing row, stale version or version exhaustion fails closed.
- Do not infer consent/entitlement from the fence; those are separate checks in the approved composite authorization boundary.

## 6. Lock and transaction order

Approved high-level boundary:
- Authorization fence F precedes domain locks where the O246/O282 flow requires it.
- Payment lock P is acquired only through \`PaymentTransactionCapability\`.
- ExternalOperation lease/fencing E is updated only through the ExternalOperation capability.
- The ExternalOperation repository does not acquire P.
- All capabilities in a composed payment UoW share the same physical connection and one manager-owned transaction.

Candidate payment order is F → P → E. This is a contract direction, not yet a globally proven deadlock-free lock graph. WP01-D remains OPEN until all legacy writer paths, account deletion, AI and reminder interactions are migrated and concurrency evidence is obtained.

SQLite \`BEGIN IMMEDIATE\` serializes writers at database level, but it does not replace the logical F/P/E ownership contracts or prove equivalent PostgreSQL behavior.

## 7. SQLite and PostgreSQL mapping

Logical contract parity is required, but this WP-A2 implementation is SQLite-first.

| Logical value | SQLite | PostgreSQL logical counterpart |
|---|---|---|
| UUID | canonical TEXT | UUID |
| positive/signed 64-bit ID/version/count | INTEGER | BIGINT |
| boolean | INTEGER CHECK 0/1 | BOOLEAN |
| enum/status/domain/reason | TEXT CHECK | TEXT + CHECK or enum type |
| digest | TEXT CHECK 64 lowercase hex | CHAR(64) or TEXT + CHECK |
| timestamp | canonical UTC TEXT | TIMESTAMPTZ |
| nullable correlation/lease values | nullable typed column | nullable typed column |

Do not infer PostgreSQL readiness from this mapping. PostgreSQL adapter, row-lock semantics, concurrent CAS tests, transaction isolation, migration and production deployment require separate work and approvals. Do not change \`STORAGE_BACKEND\` or \`DATABASE_URL\`.

## 8. Blocking design questions before DDL approval

### 8.1 Existing-user fence bootstrap population

The fence Protocol explicitly refuses to create missing rows during lock. Version zero must be blocked. Before a migration can be authored, the project must establish an exhaustive, privacy-safe inventory of user IDs across all persisted product/payment/consent/task records and define how to backfill a blocked version-zero fence for every existing user.

Do not assume \`user_answers\` alone is the complete population. The current schema has multiple user-bearing tables. No exhaustive union/query or row-count verification was performed. A missing row remains fail-closed.

### 8.2 Migration framework and schema version

Current \`init_db()\` and \`init_commercial_db()\` create and alter legacy tables at startup. G300 prohibits adding these five domain tables to routine startup. The repository's migration ledger/runner and its rollback/backup semantics have not yet been established. A dedicated, reviewed migration artifact and read-only readiness gate must be designed separately.

### 8.3 Audit retention and deletion

The schema intentionally does not encode a retention period. Legal basis, category-specific retention, legal hold, deletion/anonymization and access control require a separate legal decision. Do not add a trigger or cleanup job until those rules are approved.

### 8.4 HMAC key lifecycle

Key owner, secret storage, rotation, dual-read overlap, compromise response and retirement of old aliases remain open. The schema stores only digest + algorithm/key version, never key material.

### 8.5 Operational outbox semantics

The current notification model does not define delivery lease/attempt scheduling. The schema stores only typed notification identity and outcome markers. Any additional scheduling semantics require an explicit contract decision and must not compete with ExternalOperation as provider-effect authority.

### 8.6 Database file and backend selection

The legacy \`get_db()\` resolves \`SQLITE_DB_PATH\` or relative \`users_data.db\`; its context manager owns and closes its own connection. A future dedicated connection factory must resolve exactly the same approved DB path, set \`sqlite3.Row\`, and fail closed if backend/path configuration is inconsistent. This design does not select or change the production path.

## 9. Readiness contract (read-only)

A readiness capability may report ready only if:
- all five tables exist with expected columns;
- required PK/FK/UNIQUE/CHECK constraints are present and validated;
- required indexes exist;
- foreign-key enforcement is enabled on the session;
- migration version is exactly supported;
- no unsupported schema drift is detected.

Readiness must not create tables, add columns, repair rows, backfill fences, or mutate a migration ledger. Missing/incompatible schema means not ready and protected workflows fail closed. Exact introspection queries and migration-version source are part of the later migration design.

## 10. Acceptance criteria for adapter implementation

Before adapter implementation can be approved:
1. Resolve the blocking questions in section 8, especially exhaustive version-zero fence bootstrap.
2. Produce reviewed SQL DDL with exact column definitions and constraints from sections 3–4.
3. Review all foreign-key delete actions and retention/hold implications; default to RESTRICT/no cascade until legal retention is approved.
4. Prove operation + alias + audit + outbox mutations are atomic.
5. Prove fence CAS and missing-row fail-closed behavior.
6. Define the dedicated connection factory and backend/path guard.
7. Define read-only schema readiness and migration-version mechanism.
8. Define the capability builder that injects the same connection into AuthorizationFence, Payment and ExternalOperation capabilities.
9. Prepare separate test-authoring and test-execution approval packets.
10. Re-fetch every source file and SHA before implementation; this spec is not a substitute for a fresh baseline.

## 11. Permissions and work status

This document is documentation/static design only. It does not authorize:
- SQL/DDL or migration code;
- database/Neon inspection, reads or writes;
- adapter/repository/capability implementation;
- runtime wiring or payment workflow changes;
- test authoring or execution, compilation, GitHub Actions;
- Telegram/provider calls, Infrlo or production changes;
- deployment, merge or PR workflow changes.

No tests, compile, Actions, database/Neon, Telegram/provider, Infrlo, production, deployment, merge or PR workflow were performed.

## 12. Decision

G301 provides the detailed SQLite-first logical schema specification required by O300. It is sufficiently concrete to expose the remaining design gates, but it is **not yet a DDL-ready migration approval**.

The next safe step is a separate documentation-only migration and bootstrap design:
- identify the exhaustive existing-user population and safe blocked-fence backfill;
- define a migration ledger/runner outside routine startup;
- define the exact read-only schema readiness checks and rollback/restore evidence.

Only after those are resolved should an owner packet request permission for DDL/migration authoring. Adapter implementation and tests remain separate approvals.
