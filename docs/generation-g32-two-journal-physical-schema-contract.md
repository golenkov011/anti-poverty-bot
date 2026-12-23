# G32 — physical schema contract for the two journals

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: physical schema specification; no executable migration/DDL, adapter, DB connection or runtime test.

## 1. Scope and canonical boundaries

G32 defines the column/type/constraint contract that future SQLite and PostgreSQL DDL must satisfy. It does not apply schema.

Two independent persistence journals are mandatory:

A. Generation lifecycle:
- user_data_generations
- generation_user_locks (PostgreSQL mutex; SQLite write serialization is BEGIN IMMEDIATE)
- generation_operations
- generation_operation_steps
- generation_operation_audit
- generation_notification_outbox

B. External side effects:
- external_operations
- external_operation_audit
- external_operation_notifications

Do not merge these journals. Payment source-of-truth tables, AI usage reservation/accounting, consent evidence and deletion ledger remain separate bounded contexts. PAYMENT external operations must not receive generation_id.

## 2. Backend representation rules

| Logical value | SQLite | PostgreSQL |
|---|---|---|
| UUID | TEXT, canonical lowercase hyphenated UUID | UUID |
| positive user ID | INTEGER | BIGINT |
| UTC instant | TEXT canonical RFC3339/ISO-8601 with explicit Z and fixed precision | TIMESTAMPTZ |
| SHA-256 digest | TEXT length 64 lowercase hex | CHAR(64) or TEXT + CHECK |
| enum/code | TEXT + CHECK/allowlist validation | TEXT + CHECK/allowlist validation |
| monotonic version/count | INTEGER | BIGINT |
| approved variables | canonical JSON TEXT | JSONB |
| booleans | INTEGER constrained to 0/1 | BOOLEAN |

All datetimes must be normalized to UTC at repository boundaries. SQLite timestamp strings must use one canonical precision and lexical ordering must match chronological ordering. Do not mix naive timestamps, offsets, or variable precision. JSON is never a place for prompts, financial answers, raw evidence, charge IDs or secrets.

## 3. Lifecycle schema contract

### 3.1 user_data_generations

Required columns:
- generation_id UUID primary key;
- user_id positive;
- generation_no positive;
- state from GenerationState;
- consent_version non-empty;
- row_version positive;
- created_at, updated_at UTC;
- activated_at, closed_at nullable UTC.

Required constraints/indexes:
- UNIQUE(user_id, generation_id) for composite ownership references;
- UNIQUE(user_id, generation_no);
- UNIQUE(user_id, generation_id, generation_no), so an operation can enforce generation_no against its exact parent with a composite FK;
- CHECK generation_no > 0 and row_version > 0;
- CHECK state belongs to opening, active, closing, closed, replay_required;
- partial unique index on user_id for unresolved states opening/active/closing/replay_required;
- index for exact user/state lookup and recovery ordering.
- state/timestamp consistency CHECK must be finalized against the approved transition matrix.

### 3.2 generation_user_locks

PostgreSQL:
- user_id primary key, positive;
- created_at UTC, immutable;
- persistent row, never deleted during generation close/revoke/delete;
- create-if-absent then SELECT FOR UPDATE before generation/operation locks.

SQLite:
- no separate mutex table required for the initial adapter; BEGIN IMMEDIATE is acquired before any lifecycle state read.
- if a later shared lock table is introduced, it requires explicit cross-backend review and cannot be casually added to one backend only.

### 3.3 generation_operations

Required columns:
- operation_id UUID primary key;
- user_id positive, generation_id UUID, generation_no positive;
- operation_type non-empty versioned code;
- request_fingerprint SHA-256;
- procedure_version non-empty;
- state approved aggregate lifecycle enum;
- row_version positive;
- current_step nullable allowlisted step code;
- next_attempt_at nullable UTC;
- attempt_count non-negative;
- last_safe_error_code nullable allowlisted code;
- created_at, updated_at UTC;
- completed_at nullable UTC;
- reviewed_at nullable UTC;
- reviewed_by_ref nullable opaque/hash reference.

Constraints:
- composite FK (user_id,generation_id,generation_no) → user_data_generations(user_id,generation_id,generation_no), RESTRICT;
- CHECK row_version > 0, attempt_count >= 0;
- completed_at set iff state is COMPLETED;
- reviewed_at and reviewed_by_ref paired;
- operation type/procedure version and state validated against versioned application allowlists;
- bounded recovery index (state,next_attempt_at,created_at,operation_id);
- unique idempotency policy: operation_id is primary identity; same ID + same immutable identity is idempotent, mismatch is conflict.

BLOCKER: exact aggregate state enum and transition table are not yet normative. Do not write executable CHECK values until owner/architecture review resolves the G1/G5 mismatch.

### 3.4 generation_operation_steps

Required columns:
- step_id UUID primary key;
- operation_id UUID not null;
- step_name versioned code;
- step_state enum;
- idempotency_key non-empty opaque key;
- side_effect_class enum;
- attempt_count non-negative;
- lease_owner nullable;
- lease_token nullable UUID;
- fencing_version non-negative;
- lease_until nullable UTC;
- started_at, last_attempt_at, completed_at nullable UTC;
- outcome_class, safe_result_code nullable allowlisted codes;
- retry_after nullable UTC;
- row_version positive.

Constraints:
- FK operation_id → generation_operations;
- UNIQUE(operation_id,step_id) to support an audit FK that proves step ownership;
- UNIQUE(operation_id,step_name);
- UNIQUE(idempotency_key);
- lease_owner, lease_token and lease_until are either all present for claimed/running or all absent otherwise;
- claimed/running require fencing_version > 0;
- succeeded/skipped require completed_at; other states must not set it;
- row_version > 0 and attempt_count >= 0;
- index (step_state,retry_after,operation_id) for bounded recovery scan.

Allowed step states: pending, claimed, running, succeeded, skipped, retryable_failure, unknown, needs_review.
Allowed side-effect classes: local_transaction, external_idempotent, external_non_idempotent, read_only.

### 3.5 generation_operation_audit

Required columns:
- audit_event_id UUID primary key;
- operation_id UUID not null;
- step_id nullable UUID;
- actor_ref nullable opaque/hash;
- action_code non-empty allowlisted code;
- prior_state nullable;
- resulting_state non-empty;
- evidence_ref nullable opaque/hash;
- reason_code nullable allowlisted code;
- created_at UTC.

Constraints:
- FK operation_id → generation_operations;
- optional composite FK (operation_id,step_id) → generation_operation_steps(operation_id,step_id), so an audit event cannot reference a step from another operation;
- append-only repository contract; ordinary worker role cannot UPDATE/DELETE audit rows;
- index (operation_id,created_at,audit_event_id).
- audit contains references/codes only, never evidence body, charge ID, prompt, financial data or secret.

### 3.6 generation_notification_outbox

Required columns:
- notification_id UUID primary key;
- operation_id UUID not null;
- notification_kind allowlisted code;
- recipient_ref_hash SHA-256;
- template_key allowlisted code;
- approved_variables JSON;
- state pending/sending/delivered/delivery_unknown/needs_review;
- created_at UTC;
- claimed_at, delivered_at, lease_until nullable UTC;
- lease_owner nullable opaque worker reference;
- lease_token nullable UUID;
- fencing_version non-negative;
- row_version positive;
- attempt_count non-negative;
- last_attempt_at nullable UTC.

Constraints:
- FK operation_id → generation_operations;
- UNIQUE(operation_id,notification_kind);
- sending requires lease owner, lease token, lease_until and positive fencing_version; non-sending states clear lease fields;
- delivered requires delivered_at; other states do not set delivered_at;
- expired sending lease transitions to delivery_unknown, never directly to pending, because Telegram may have accepted the send before a crash;
- every delivery transition uses exact notification_id + lease_token + fencing_version + expected row_version CAS;
- approved_variables schema is template-specific and rejects unknown/sensitive keys.
- delivery is separate from business completion; no retry of the lifecycle operation is triggered by outbox retry.

## 4. External side-effect schema contract

### 4.1 external_operations

Required columns from ExternalOperationEnvelope/Record:
- operation_id UUID primary key;
- UNIQUE(operation_id,domain) to support exact audit-domain ownership;
- domain PRODUCT/PAYMENT/OPERATIONAL;
- operation_type non-empty, max 100;
- provider non-empty, max 80;
- fingerprint SHA-256;
- created_at, updated_at UTC;
- user_id nullable positive;
- generation_id nullable UUID;
- external_reference_hash nullable SHA-256;
- status PREPARED/CLAIMED/RUNNING/SUCCEEDED/RETRYABLE_FAILURE/UNKNOWN/NEEDS_REVIEW/CANCELLED;
- attempt_count non-negative;
- fencing_version non-negative;
- lease_owner nullable opaque worker reference (max 128 chars);
- lease_token nullable UUID;
- lease_expires_at nullable UTC;
- completed_at nullable UTC.

Domain/scope CHECK:
- PRODUCT: user_id and generation_id required; composite FK to generation; generation must be ACTIVE except explicit close-saga authorization at repository boundary.
- PAYMENT: user_id required; generation_id must be NULL; no FK/lock to generation tables.
- OPERATIONAL: either both user_id and generation_id are NULL (global), or both are present (scoped); never one without the other.
- external_reference_hash is a digest only; no raw provider reference.

Lease CHECK:
- CLAIMED/RUNNING require lease_owner, lease_token and lease_expires_at;
- lease_owner is persisted diagnostic/recovery metadata, not an authorization credential;
- all other statuses clear lease_owner and both lease fields;
- SUCCEEDED requires completed_at; non-success states clear completed_at;
- fencing_version >= 0 and attempt_count >= 0.

Indexes:
- (status,created_at,operation_id) for bounded unresolved scans;
- (domain,status,created_at,operation_id);
- scoped product lookup (user_id,generation_id) where applicable.
No unique constraint on provider or fingerprint alone; idempotency is exact operation_id + immutable envelope comparison.

### 4.2 external_operation_audit

Columns:
- event_id UUID primary key;
- operation_id UUID not null;
- domain;
- action_code max 80;
- prior_status nullable;
- resulting_status;
- actor_ref_hash nullable SHA-256;
- evidence_ref_hash nullable SHA-256;
- created_at UTC.

Constraints:
- composite FK (operation_id,domain) → external_operations(operation_id,domain);
- append-only access policy;
- index (operation_id,created_at,event_id);
- audit append atomic with operation insert/claim/CAS/expiry/reconciliation.

### 4.3 external_operation_notifications

Columns:
- notification_id UUID primary key;
- operation_id UUID not null;
- notification_kind max 80;
- recipient_ref_hash SHA-256;
- template_key max 100;
- created_at UTC;
- delivered_at nullable UTC;
- delivery_unknown boolean;
- unique (operation_id,notification_kind);
- FK operation_id → external_operations;
- delivered_at and delivery_unknown are mutually exclusive.

This external notification contract is intentionally only a durable notification-intent ledger: the current DTO has created_at/delivered_at/delivery_unknown and the UoW exposes enqueue only, not claim/send/ack methods. It is not yet a complete delivery outbox/worker contract. If delivery execution is assigned to this table, extend DTO, UoW, coordinator, state machine and schema together before adapter coding; do not silently add physical-only columns.

## 5. Cross-journal integrity and lock rules

- Never store a lifecycle operation ID as an external operation ID unless there is an explicit opaque correlation field and approved relationship.
- No cross-journal FK: each journal owns its own operation identity and lifecycle.
- Product external operation: user lifecycle mutex → generation row → external operation row.
- Payment external operation: payment mutex → exact payment/chain row → external operation row.
- Never acquire payment lock while holding generation lock, or vice versa.
- No network I/O inside either UoW.
- Every claim/CAS/expiry/reconciliation and its audit event is one transaction.
- Expiry CAS requires exact operation_id + expected status + lease_token + fencing_version.
- UNKNOWN/NEEDS_REVIEW reconciliation CAS requires exact operation_id + expected status + fencing_version.
- Every mutation must lock the exact external_operations row (e.g. SELECT FOR UPDATE) or use one atomic UPDATE with all expected predicates and require rowcount=1. A failed CAS must abort the UoW so its audit append rolls back.
- UNKNOWN and NEEDS_REVIEW are excluded from automatic due queues.
- External non-idempotent lease expiry becomes UNKNOWN; no blind retry.
- Deletion/revoke close saga remains the lifecycle journal's responsibility.

## 6. G25 ownership manifest reconciliation

The current G25 JSON was read and parsed on this branch: 37 logical table entries. It already contains all four relevant names:
- generation_user_locks (OPERATIONAL; PostgreSQL mutex; new schema, no legacy backfill);
- external_operations (OPERATIONAL; new schema, no legacy backfill);
- external_operation_audit (OPERATIONAL; new schema, no legacy backfill);
- external_operation_notifications (OPERATIONAL; new schema, no legacy backfill).

It also contains generation_operations, generation_operation_steps, generation_operation_audit and generation_notification_outbox as OPERATIONAL control-plane tables. Therefore G32 requires no G25 table-name delta at this point.

This is a naming/coverage verification only. G25 remains provisional, not owner-approved, and does not prove physical PK/FK/CHECK/index/retention correctness. Do not label external journals as PRODUCT because PAYMENT-domain rows intentionally have no generation_id.

## 7. Unresolved blockers before executable DDL

1. Aggregate lifecycle operation states and transitions.
2. Versioned procedure and step allowlists, including upgrade/recovery compatibility.
3. Whether lifecycle outbox requires durable lease/fencing fields and a full delivery state machine.
4. Whether external notifications require lease/fencing fields; current DTO does not contain them.
5. Exact database role/privilege model for append-only audit.
6. Retention and deletion rules for audit, recipient hashes and operation metadata.
7. Approved G25 ownership and exact physical table list.
8. D-02, D-03, D-07, D-08 and D-09 decisions.
9. Actual SQLite and PostgreSQL behavior proven by isolated backend tests after permission.

G32 is a contract, not executable SQL. Do not create adapters or migrations by treating the listed draft constraints as owner-approved.

## 8. Verification status

Static review only. No schema/DDL executed, no DB connection, no migration, no runtime tests or Actions. Production, Infrlo, Neon and secrets untouched. PR workflow unchanged.
