# G303 — G301 schema-specification conformance review and correction register

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation/static comparison only.

## 1. Purpose

Review G301 against the exact current domain model, repository Protocols, fence model and transaction capability contract. Identify whether the proposed logical schema can faithfully reconstruct the typed records and enforce the approved uniqueness/CAS/lease invariants.

No code, tests, SQL, migration, database or environment was changed or executed.

## 2. Source fingerprints

- G301: `4bd86c5fc1b2e4a43494c0d76184d33bb2fffd76`
- \`external_operation.py\`: \`d7afd92a65e29467398a275a87151cdcceb94f18\`
- \`external_operation_repository.py\`: \`31341316a8b609f90304b8034ef9c4d74caeb3bd\`
- \`user_authorization_fence.py\`: \`c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a\`
- \`transaction_uow.py\`: \`eba13fe6c23536c163c6b1fdeb4efa266df6a330\`
- \`generation_models.py\`: \`d81ae490e2e7f8b9386bd45042cf7b33520f96e4\`

## 3. Conformance findings

### C-01 — Domain record fields are represented

G301 covers all persisted fields from:
- \`ExternalOperationEnvelope\` and \`ExternalOperationRecord\`;
- \`ExternalOperationIdentity\`;
- \`ExternalOperationAuditEvent\`;
- \`ExternalOperationNotification\`;
- \`UserAuthorizationFenceRecord\`.

The fingerprint's stored value is the lowercase SHA-256 digest from \`GenerationOperationFingerprint.value\`; its schema version is stored separately. Workflow ID remains correlation only and is not part of canonical identity.

<badge color="success">Conforms at field level</badge>

### C-02 — Signed 64-bit SQLite bounds need to be explicit

Python validates \`attempt_count\` and \`fencing_version\` as non-negative integers, but SQLite INTEGER is signed 64-bit. G301 already bounds fencing_version and AuthorizationFence version, but does not state the maximum for attempt_count.

Correction:
- constrain both \`attempt_count\` and \`fencing_version\` to 0..9223372036854775807 in SQLite;
- adapter rejects values outside this range before binding;
- overflow fails closed; it must not wrap, clamp or reset.

### C-03 — Alias-to-envelope consistency must be explicit

The alias composite key correctly includes domain, user, provider, operation type, reference digest, algorithm version and key version. However, the repository must additionally enforce that each alias's domain/user/provider/operation_type equals the owning operation envelope.

Correction:
- alias registration checks exact owner-envelope scope match;
- for an envelope with a non-null initial external-reference digest, its corresponding versioned alias must be present in the alias table in the same transaction;
- an alias cannot be attached to a different operation, even if the caller supplies a matching operation_id;
- all alias conflicts are hard conflicts unless the exact same alias already resolves to the same operation and the immutable fingerprint/workflow correlation match.

### C-04 — Lease recovery index needs lease expiry

G301's operation scan index uses status/updated_at/operation_id. Expired CLAIMED/RUNNING recovery is explicitly based on lease expiry, so the index should include \`lease_expires_at\`.

Correction:
- add an index on \`(status, lease_expires_at, updated_at, operation_id)\`;
- retain a separate domain/status/updated_at index for unresolved views if query plans justify it;
- do not create an automatic retry index or policy for UNKNOWN/NEEDS_REVIEW.

### C-05 — Fence initial state exactly matches pure model

The current fence model requires:
- version 0 → blocked and reason NULL;
- version > 0 → valid reason;
- AUTHORIZED_RESTORE → unblocked;
- all other transition reasons → blocked;
- transitions use expected-version compare-and-swap and never create a row.

G301 accurately reflects this. The remaining unresolved part is not the state model; it is the exhaustive migration/bootstrap source population, which G302 identified as a target-database evidence gate.

<badge color="success">Conforms at domain-state level</badge>

### C-06 — Audit/outbox ownership is consistent

The repository Protocol requires audit append, unique notification enqueue, and atomic state/audit/outbox changes. G301 keeps these as separate tables, uses the approved notification uniqueness key, and does not add a competing provider-effect lease.

No contradiction found.

### C-07 — One-connection composition remains a separate implementation proof

The UoW contracts require the fence, payment lock and ExternalOperation capabilities to be composed in one transaction. G301 correctly states one manager-owned physical connection and no nested \`get_db()\`. This is a schema requirement, not something schema constraints can prove. A later capability-builder test must prove object identity of the shared connection and manager lifecycle.

## 4. Required G301 corrections

Apply only these documentation corrections to G301:
1. Add SQLite signed-64-bit upper bound for attempt_count.
2. Add explicit alias-to-envelope scope matching and initial-alias presence requirement.
3. Add lease-expiry composite index.
4. Include \`generation_models.py\` in the source fingerprint list.

These corrections do not change the five-table design or any O300 owner decision.

## 5. Remaining blockers after correction

Even after G301 is corrected:
- no target database has been inspected;
- the exhaustive set of actual existing user IDs and row counts is unknown;
- nullable legacy recovery owner orphans are unknown;
- the database path, WAL mode, backup/restore behavior and migration target are unverified;
- no dedicated migration runner/ledger has been approved or implemented;
- legal retention and HMAC key lifecycle remain open;
- DDL/migration, adapter, tests, runtime wiring and production remain unapproved.

## 6. Decision

G301 is structurally aligned with the current typed contracts after the four small documentation corrections above. It is not DDL authorization and does not establish runtime correctness.

Next safe step: incorporate the corrections into G301, then prepare a narrowly scoped owner packet for the next gate. A read-only target database inspection must not use Infrlo production unless the owner explicitly approves that exact target and scope. If no isolated target exists, stop at static source evidence and request a separate decision on a safe disposable target.

## 7. Verification

- Static source readback only.
- No source/test/DDL/migration edits.
- No tests, compile, Actions, DB/Neon/Infrlo, Telegram/provider, production, deployment, merge or PR workflow.
