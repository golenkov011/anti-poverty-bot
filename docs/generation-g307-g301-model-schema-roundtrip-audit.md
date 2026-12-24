# G307 — G301 persistence round-trip and model/schema conformance audit

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: static source-to-schema comparison.

## 1. Purpose

This audit checks whether G301 can persist and reconstruct the exact typed values in the current ExternalOperation, audit, notification and AuthorizationFence models.

It is based on source readback only. No database, SQL, tests or runtime behavior was exercised.

## 2. Source fingerprints

- G301 before this audit: \`3eb94374b3ee404dd7ff4cb0b8a4c12e285d7592\`
- \`external_operation.py\`: \`d7afd92a65e29467398a275a87151cdcceb94f18\`
- \`external_operation_repository.py\`: \`31341316a8b609f90304b8034ef9c4d74caeb3bd\`
- \`generation_models.py\`: \`d81ae490e2e7f8b9386bd45042cf7b33520f96e4\`
- \`user_authorization_fence.py\`: \`c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a\`
- \`transaction_uow.py\`: \`eba13fe6c23536c163c6b1fdeb4efa266df6a330\`

## 3. Findings

### F-01 — ExternalOperation has two distinct creation timestamps

\`ExternalOperationEnvelope\` contains \`envelope.created_at\`.
\`ExternalOperationRecord\` separately contains \`record.created_at\`.

The model constructor \`new_external_operation()\` initializes both to the same value, but \`ExternalOperationRecord.__post_init__\` does not require equality. A valid record can therefore contain different values.

G301 currently persists only one \`created_at\` column mapped to \`record.created_at\`. That loses the envelope timestamp and prevents exact typed round-trip reconstruction.

<badge color="danger">Required correction</badge>

Correction:
- keep \`created_at\` as \`record.created_at\` for compatibility with the current G301 indexes and record semantics;
- add \`envelope_created_at\` as a separate NOT NULL canonical UTC timestamp mapped to \`envelope.created_at\`;
- readiness must require both columns;
- adapter reconstruction must restore the two fields independently and must not silently copy one into the other.

### F-02 — Timestamp ordering constraints are stricter than current model validation

G301 proposes:
- \`updated_at >= created_at\`;
- \`completed_at >= created_at\`;
- \`delivered_at >= created_at\`.

Current \`ExternalOperationRecord\` and \`ExternalOperationNotification\` validate timezone awareness and state/lease consistency but do not validate these chronological relationships. The database would therefore reject some values accepted by the Python model.

This is not necessarily an unsafe invariant, but it is a contract mismatch. Before DDL, one of these must be selected:
1. approve corresponding domain/adapter validation as part of a separately authorized source change; or
2. remove those chronological CHECK constraints and keep only timestamp-format/type validation.

No choice is made here; no source changes are authorized.

### F-03 — Signed 64-bit bounds must cover every persisted integer

G301/G303 now bound \`attempt_count\` and \`fencing_version\`. The current model also has:
- \`fingerprint_schema_version\` (positive Python int);
- AuthorizationFence version (already explicitly bounded in its model);
- positive \`user_id\` values;
- integer identifiers/counters in supporting systems.

For the five-table O300 schema, \`fingerprint_schema_version\` must also be constrained to 1..9223372036854775807 and rejected before SQLite binding if outside range. This is a storage-representation bound, not a change to the fingerprint semantics.

### F-04 — Audit/outbox parent-scope consistency is repository-level

The audit DTO includes both \`operation_id\` and \`domain\`. The notification DTO includes \`operation_id\`. Foreign keys ensure parent existence but do not ensure the audit event's domain equals the parent operation's domain.

The repository must validate:
- audit event \`domain\` exactly equals the parent operation envelope's domain;
- event prior/resulting statuses are valid for the operation transition being recorded;
- the event ID is immutable and duplicate-content behavior is idempotent only for byte-equivalent typed content;
- notification \`operation_id\` points to the exact operation whose workflow enqueued it.

These are transaction/repository acceptance requirements; no additional tables are required.

### F-05 — Alias owner-scope checks remain required

The G301 correction requires exact equality of alias domain/user/provider/operation type with the parent envelope. This matches \`ExternalOperationIdentity\` and the repository Protocol's atomic alias registration requirements.

The canonical identity does not include \`workflow_id\`; workflow correlation must be compared separately and never used to remap an alias.

### F-06 — Fence model mapping is faithful

G301's fence state checks match \`UserAuthorizationFenceRecord\`:
- version 0 → blocked, reason NULL;
- positive version → valid reason;
- AUTHORIZED_RESTORE → unblocked;
- other transition reasons → blocked;
- transition requires exact expected version and increments by one;
- missing row is not created by lock/read.

The model's signed-64-bit upper bound is \`(1 << 63) - 1\`.

## 4. Required G301 correction and unresolved choices

Apply these documentation-only changes:
1. Add \`envelope_created_at\` to \`external_operations\`.
2. Require \`fingerprint_schema_version\` to fit signed 64-bit SQLite INTEGER.
3. Add repository-level audit parent-domain/status consistency requirements.
4. Clearly mark the three timestamp-ordering CHECKs as unresolved model/schema alignment, not established Python invariants.

Do not change Python source, Protocols, tests, SQL or database schema.

## 5. Updated DDL readiness status

G301 is a useful logical specification, but not DDL-ready until:
- F-01 is reflected in the schema;
- F-02 has an owner-approved model/adapter decision;
- F-03/F-04 are incorporated in the adapter contract;
- G302/G305/G306 target-database bootstrap facts are resolved on a separately approved safe target;
- migration runner, backup, rollback and retention policy are approved.

## 6. Permissions and verification

- Static source readback only.
- No database or hosted environment accessed.
- No source/test/DDL/migration files changed.
- No tests, compile, Actions, Telegram/provider, deployment, merge or PR workflow.
