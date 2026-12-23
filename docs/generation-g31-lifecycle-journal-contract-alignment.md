# G31 — lifecycle journal model and repository contract alignment

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static contract specification; no runtime model, adapter, DDL, database or migration changes.

## 1. Purpose and authority

G31 converts G5 lifecycle-journal requirements into a backend-neutral implementation contract and identifies the gap between G1 and G5.

Canonical lifecycle tables:
- user_data_generations
- generation_operations
- generation_operation_steps
- generation_operation_audit
- generation_notification_outbox

The generic external side-effect journal remains separate:
- external_operations
- external_operation_audit
- external_operation_notifications

Payment source tables, AI usage reservations and the external deletion ledger are not replaced by either journal. The old generation_operation_intents name must not be reintroduced.

## 2. Current source contract gap

The current generation_repository.py::GenerationOperationRecord contains:
operation_id, user_id, generation_id, operation, status, fingerprint, created_at, updated_at, completed_at.

G5 requires additional durable lifecycle identity and recovery metadata. The current record is therefore insufficient for adapter implementation and must not be silently mapped to a reduced physical row.

The G1 GenerationOperationStatus enum currently has:
PREPARED, CLOSING, LEDGER_PENDING, APPLIED, COMPLETED, NEEDS_REVIEW.

G5 describes aggregate operation state and per-step state separately, but does not yet provide a fully normative aggregate-state transition table. Do not infer that step states and aggregate operation states are interchangeable. Approve the aggregate transition table and map coordinator actions before implementation.

## 3. Canonical lifecycle operation record

The eventual immutable typed record must carry:

| Field | Type / rule | Mutability |
|---|---|---|
| operation_id | UUID primary identity | immutable |
| user_id | positive integer; local restricted identifier | immutable |
| generation_id | UUID; composite ownership FK with user_id | immutable |
| generation_no | positive integer; must match parent generation | immutable |
| operation_type | non-empty versioned allowlist code, max 100 chars | immutable |
| request_fingerprint | lowercase SHA-256 hex | immutable |
| procedure_version | non-empty version identifier, max 80 chars | immutable |
| created_at | timezone-aware UTC instant | immutable |
| state | approved lifecycle aggregate enum | mutable by CAS |
| row_version | positive integer, increments on every aggregate mutation | mutable by CAS |
| current_step | nullable allowlisted step name for procedure_version | mutable |
| next_attempt_at | nullable timezone-aware UTC instant | mutable |
| attempt_count | integer >= 0 | mutable |
| last_safe_error_code | nullable allowlisted non-sensitive code, max 80 chars | mutable |
| completed_at | nullable UTC; set only on COMPLETED | mutable |
| reviewed_at | nullable UTC; paired with reviewer reference | mutable |
| reviewed_by_ref | nullable opaque/hash reference; no raw operator identity | mutable |

Fingerprint canonicalization remains deterministic and scalar-only. Exclude financial answers, free text, Telegram charge IDs, invoice payloads, prompts, credentials and secrets. Procedure upgrades do not rewrite existing operation identity.

current_step is a projection for efficient recovery, not an alternative source of truth to step rows. The dependency graph and step states remain authoritative for whether a procedure can advance.

## 4. Canonical lifecycle step record

A typed immutable step record must contain:

| Field | Type / rule |
|---|---|
| step_id | UUID |
| operation_id | UUID, FK to lifecycle operation |
| step_name | versioned allowlist code, max 100 chars |
| idempotency_key | opaque stable non-empty key, max 160 chars; unique |
| side_effect_class | local_transaction, external_idempotent, external_non_idempotent, read_only |
| step_state | pending, claimed, running, succeeded, skipped, retryable_failure, unknown, needs_review |
| attempt_count | integer >= 0 |
| lease_owner | nullable opaque worker reference, max 128 chars |
| lease_token | nullable UUID |
| fencing_version | integer >= 0; strictly increases on claim |
| lease_until | nullable UTC instant |
| started_at / last_attempt_at / completed_at | nullable UTC instants |
| outcome_class | nullable allowlisted non-sensitive code |
| safe_result_code | nullable allowlisted non-sensitive code |
| retry_after | nullable UTC instant |
| row_version | positive integer, incremented on CAS |

Required invariants:
- unique (operation_id, step_name);
- unique idempotency_key;
- exact operation FK;
- lease owner/token/expiry are either all present for CLAIMED/RUNNING or all absent otherwise;
- CLAIMED/RUNNING requires positive fencing_version;
- SUCCEEDED/SKIPPED requires completed_at; non-terminal states must not set it;
- result transition requires exact operation_id + step_id + lease_token + fencing_version + expected state + expected row_version;
- step identity fields never change after insertion.

An expired CLAIMED/RUNNING step with an external non-idempotent side effect becomes UNKNOWN, never automatically retryable. Local/read-only work may be reclaimed only after transaction/checkpoint evidence. External idempotent retry is permitted only with a documented provider guarantee and the same idempotency key.

## 5. Audit and notification contracts

### Lifecycle audit event

Required fields:
- audit_event_id UUID;
- operation_id UUID;
- optional step_id UUID; when present it must belong to the same operation_id (enforce composite `(operation_id, step_id)` reference, not a step_id-only FK);
- actor_ref opaque/hash, never raw personal identity;
- action_code allowlisted, max 80 chars;
- prior_state and resulting_state;
- evidence_ref opaque/hash, nullable;
- reason_code allowlisted, nullable;
- created_at UTC.

Audit is append-only at repository API level. Duplicate event ID with identical content is idempotent; same ID with different content conflicts. Do not store evidence body, charge ID, prompt, financial answer or secret.

### Lifecycle notification outbox record

Required fields:
- notification_id UUID;
- operation_id UUID;
- notification_kind allowlisted, max 80 chars;
- recipient_ref_hash SHA-256;
- template_key allowlisted, max 100 chars;
- approved_variables_json containing only non-sensitive template variables;
- state: pending / sending / delivered / delivery_unknown / needs_review;
- created_at, claimed_at, delivered_at, lease_until UTC nullable as appropriate;
- lease_owner opaque worker reference, lease_token UUID, fencing_version and row_version for concurrent delivery;
- attempt_count >= 0 and last_attempt_at UTC nullable.

Delivery invariants:
- PENDING has no active lease; SENDING has complete owner/token/expiry and fencing_version > 0;
- DELIVERED requires delivered_at and clears lease; DELIVERY_UNKNOWN and NEEDS_REVIEW clear lease and require reconciliation evidence before a retry policy can be applied;
- an expired SENDING lease becomes DELIVERY_UNKNOWN, not PENDING, because Telegram may have accepted the send before the process crashed;
- stale delivery workers cannot write results without exact notification_id + lease_token + fencing_version + row_version CAS;
- notification retry/reconciliation never replays lifecycle cleanup or ledger operations.

Unique key: (operation_id, notification_kind).

Outbox delivery is independent from lifecycle completion. Completion and outbox insertion must be atomic, but a notification timeout must never re-run cleanup, ledger append or cancellation. Recipient-reference retention and Telegram user-ID handling remain owner/legal decisions.

## 6. Required repository/UoW surface

The lifecycle UoW must expose atomic methods equivalent to:

1. lock_user_lifecycle(user_id) — serialize first-generation creation and lifecycle changes.
2. lock_generation(user_id, generation_id) — exact composite ownership.
3. get_generation(user_id, generation_id) / get_active_generation(user_id).
4. insert_opening_generation(generation, operation) — parent + operation atomically.
5. get_operation(operation_id) / insert_operation(operation).
6. compare_and_set_operation(... expected_state, expected_row_version, operation_id ...).
7. insert_step(step) / get_step(operation_id, step_name).
8. claim_step(... expected state, lease token, owner, expiry ...) — increment fencing_version and attempt_count atomically.
9. transition_step(... exact lease token, fencing_version, expected row_version ...).
10. expire_step_lease(...) — exact expiry check; external non-idempotent becomes UNKNOWN.
11. append_audit_event(event).
12. enqueue_notification(notification) / claim_notification(...) / transition_notification(...).
13. list_due_operations(now, limit), list_unresolved_operations(limit) — bounded deterministic scans, max 500.

All state changes and corresponding audit/step/outbox writes must share one caller-owned UoW. No method commits independently. No provider, Telegram, deletion-ledger or other network call is permitted inside the UoW. SQLite write UoW starts with BEGIN IMMEDIATE before lifecycle reads; PostgreSQL uses persistent per-user mutex followed by generation → operation → step locks.

## 7. Physical schema constraints to carry into G32

Lifecycle tables must implement, at minimum:

- user_data_generations: PK generation_id; UNIQUE (user_id, generation_id); UNIQUE (user_id, generation_no); UNIQUE (user_id, generation_id, generation_no); one unresolved generation per user using a backend-appropriate partial unique index or equivalent serialized invariant.
- generation_operations: PK operation_id; composite FK (user_id, generation_id, generation_no) → user_data_generations; immutable identity NOT NULL; CHECK values for aggregate state; row_version > 0; attempt_count >= 0; unique idempotency identity policy.
- generation_operation_steps: PK step_id; FK operation_id; UNIQUE (operation_id, step_id) for composite audit ownership; UNIQUE (operation_id, step_name); UNIQUE idempotency_key; CHECK enums and lease-field pairing; row_version > 0; attempt_count >= 0.
- generation_operation_audit: PK audit_event_id; FK operation_id; optional composite FK (operation_id, step_id) to steps; append-only access policy; deterministic created_at ordering with event ID tie-breaker.
- generation_notification_outbox: PK notification_id; FK operation_id; UNIQUE (operation_id, notification_kind); lease owner/token/expiry/fencing and row-version CAS; expired SENDING becomes DELIVERY_UNKNOWN; CHECK state/lease/delivery consistency.

SQLite and PostgreSQL DDL must preserve the same logical checks. Backend-specific syntax may differ. Exact unresolved-generation predicate, JSON representation, timestamp precision, partial-index portability and append-only database privileges must be proven in G32 rather than guessed here.

## 8. Recovery ordering and safety

- Persist operation identity before any external side effect.
- Claim and commit before execution; execute network work outside the transaction.
- Persist exact result under current fencing token.
- Unknown outcome requires authoritative reconciliation, never blind retry.
- Cleanup batch and cursor/checkpoint commit atomically.
- Final postconditions precede generation CLOSED and operation COMPLETED.
- Completion and notification enqueue are one transaction.
- Restore deletion-ledger replay and integrity checks precede polling, handlers and product writers.
- Payment source-of-truth and payment lock remain outside lifecycle journal.

## 9. Open decisions — explicit blockers

Do not code adapters or execute DDL until these are resolved:
- normative aggregate operation-state transition table and mapping from current G1 enum;
- exact versioned procedure/step allowlists and compatibility policy;
- lifecycle user-mutex table ownership and first-generation lock behavior;
- audit and outbox retention, access control and recipient-reference policy;
- exact deletion-ledger receipt/reference and restore replay contract;
- D-02 key custody, D-03 audit/consent retention, D-07 legacy mapping, D-08 test DB identity/permission, D-09 backup/restore;
- approved generation table inventory and owner approval of G25.

## 10. Verification status

This document is a static contract artifact only. It does not claim that G1 models already implement these fields or methods. No Python source, DDL, migration, database, runtime test, GitHub Actions, production, Infrlo, Neon or PR workflow was changed or executed.
