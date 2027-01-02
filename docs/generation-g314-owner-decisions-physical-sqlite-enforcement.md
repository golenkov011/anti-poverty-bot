# G314 — owner decision packet: physical SQLite enforcement

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline: G313 blob SHA a4dbfe9be4151641053fd11d8d05f110b61a2657
Review type: documentation-only owner decision packet
Status: recommendations prepared; no executable SQL or DDL

## 1. Purpose and authority

G314 isolates seven remaining physical-design choices identified by G313. It offers a recommended default for each choice so the owner can approve or correct the policy before any exact DDL artifact is authored.

The packet carries forward, without reopening:
- O300-01..08: approved logical contract for the five domain tables ExternalOperation, identity aliases, audit events, notifications and UserAuthorizationFence.
- O308-01 Option A: no new timestamp chronology constraints for updated_at, completed_at or delivered_at under the current model contract.
- O308-02 Option A: separate schema_migrations metadata table with migration_key, checksum, applied_at and schema_version; unique migration_key; immutable successful receipts.
- O310-01..05: stable never-reused migration key; SHA-256 over exact immutable artifact bytes; monotonic resulting schema_version; first-migration atomicity only where proven; fail-closed history conflict handling.

G314 is a policy decision packet, not an implementation specification. Even approval of every recommendation below will not authorize SQL/DDL authoring, migration payload creation, source/test changes, database access or execution.

## 2. Owner decision summary

| ID | Physical choice | Recommended default |
|---|---|---|
| O314-01 | schema_migrations key and version uniqueness | migration_key is the table primary key; schema_version is separately UNIQUE. |
| O314-02 | checksum encoding | TEXT containing exactly 64 lowercase hexadecimal characters. |
| O314-03 | applied_at representation | TEXT in the existing canonical UTC representation: RFC 3339, six fractional digits, trailing Z. |
| O314-04 | immutable receipts and audit enforcement | Repository/capability restrictions plus database triggers that reject UPDATE and DELETE on migration receipts and audit rows. |
| O314-05 | foreign-key actions | RESTRICT on DELETE and UPDATE for aliases, audit events and notifications referencing external_operations. |
| O314-06 | validation split | SQL CHECK/keys/FKs for row-local invariants; adapters for canonical UUID/timestamp parsing; repository/domain layer for cross-row and transition invariants. |
| O314-07 | partial indexes and names | Preserve G301 column order; use explicit IS NOT NULL predicates; deterministic idx_<table>_<columns> naming. |

The owner may approve all recommendations together or identify individual IDs for correction. No decision is inferred from silence.

## 3. O314-01 — schema_migrations key and version uniqueness

**Recommended Option A**
- migration_key is the PRIMARY KEY.
- schema_version has a separate UNIQUE constraint.
- No surrogate integer key is added.

**Why**
- O308/O310 define migration_key as the stable, never-reused identity of one immutable artifact.
- O310 defines a single monotonic resulting-version chain. A unique resulting schema_version prevents two receipts from claiming the same resulting version.
- A surrogate key would add no required logical identity and would complicate the minimal ledger.

**Alternative**
- Keep migration_key as UNIQUE and add a separate surrogate primary key. This is not required by the approved logical contract and is not recommended.

**Boundary**
- The receipt continues to store the resulting schema_version only. Do not add from_schema_version or to_schema_version columns; those values remain declared by the immutable migration artifact.
- This decision does not itself prove a continuous chain. The runner must still validate each artifact's declared transition and the complete receipt history, fail-closed.

## 4. O314-02 — checksum encoding and validation

**Recommended Option A**
- Store checksum as TEXT.
- Require exactly 64 lowercase hexadecimal characters, representing the SHA-256 digest.
- Compute it over the exact approved artifact bytes under O310-02: UTF-8 without BOM, LF line endings, no runtime normalization.
- Do not add UNIQUE on checksum.

**Why**
- This is consistent with the digest representation already used by the G301 SQLite-first model.
- TEXT is inspectable and avoids introducing a separate binary encoding convention.
- Different migration artifacts may legitimately have the same digest only if their exact bytes are identical; checksum is integrity evidence, not the migration identity.

**Alternative**
- Store a 32-byte BLOB. This is compact but introduces a second representation and comparison/inspection convention. It is not recommended for the first SQLite implementation.

**Boundary**
- This choice does not alter O310's byte-level checksum contract or permit multi-file migration packages.
- The migration_key/checksum mismatch remains a hard conflict; no receipt replacement or automatic repair.

## 5. O314-03 — applied_at representation

**Recommended Option A**
- Store applied_at as TEXT in the same canonical representation used by G301 timestamps: UTC RFC 3339 with exactly six fractional digits and a trailing Z.
- The value represents the successful migration receipt commit time, not preflight start time.
- The adapter validates and serializes the canonical form.

**Why**
- A single timestamp representation reduces ambiguity across the SQLite-first schema and migration ledger.
- Lexical ordering is consistent for canonical UTC values, though it is not a substitute for parsing/validation.

**Alternative**
- Store integer Unix epoch microseconds. This is compact but creates a ledger-specific timestamp representation that differs from the established G301 contract.

**Boundary**
- This decision applies only to schema_migrations.applied_at.
- It does not authorize chronological CHECK constraints on O300 timestamps and does not change O308-01.

## 6. O314-04 — immutable migration receipts and audit rows

**Recommended Option A**
Use two complementary enforcement layers:
1. Repository/capability boundary: ordinary application code receives insert/read capability for audit rows and controlled insert/read capability for migration receipts; no ordinary update/delete operation is exposed.
2. Database triggers: reject UPDATE and DELETE against schema_migrations receipts and external_operation_audit_events rows.

**Why**
- Repository restrictions prevent accidental mutation through normal application paths.
- Triggers protect against an overlooked direct SQL update/delete path within the database connection.
- This matches the approved append-only/immutable semantics without relying only on developer convention.

**Alternatives**
- Repository-only enforcement: simpler, but a direct SQL path can mutate history.
- Trigger-only enforcement: stronger against ordinary SQL mutation, but does not replace capability design, permissions or controlled operational access.

**Additional boundary**
- Audit events remain insert-only; duplicate event_id with identical content may be treated idempotently by the repository, while different content is a hard conflict.
- Migration receipts are inserted only as part of a successful approved migration transition.
- Trigger definitions are part of the future reviewed DDL artifact and must be included in its immutable checksum.
- No trigger may create, rewrite or delete a receipt automatically.
- This recommendation does not define immutability for notification delivery fields; those require their own state-transition contract and are not silently frozen by this decision.

## 7. O314-05 — foreign-key delete/update actions

**Recommended Option A**
For each child reference from:
- external_operation_identity_aliases.operation_id;
- external_operation_audit_events.operation_id;
- external_operation_notifications.operation_id;

use RESTRICT for both parent DELETE and parent key UPDATE.

**Why**
- Operation identity is durable and referenced by aliases, audit and notification evidence.
- Cascading deletion could erase payment/provider-effect evidence or audit history.
- Parent operation identifiers are immutable identities and should not be rewritten.
- This is consistent with G301/G313's restrictive/no-cascade default pending legal retention approval.

**Alternative**
- NO ACTION may be considered only if the owner wants deferred constraint behavior and the exact transaction semantics are reviewed. It is not recommended as the default.
- CASCADE is not recommended and is not approved by this packet.

**Boundary**
- No FK to legacy user tables is introduced for UserAuthorizationFence.
- This choice does not settle legal retention, account-deletion, legal-hold or erasure policy. Those remain separate legal/product decisions.
- No cascade is authorized for migration receipts, audit rows or fences.

## 8. O314-06 — SQL CHECK versus adapter/repository enforcement

**Recommended Option A: layered enforcement**

**Database constraints should enforce**
- NOT NULL, PRIMARY KEY, UNIQUE and declared FOREIGN KEY relationships;
- booleans restricted to integer 0/1;
- exact enum/status value sets where stable;
- row-local numeric bounds and row-local paired-field/scope/lease/fence invariants;
- row-local consistency such as completed_at presence matching SUCCEEDED and the approved notification delivery_unknown/delivered_at rule.

**Adapters should enforce**
- parsing and canonical serialization of UUID text;
- parsing and canonical serialization of timestamps;
- digest format and other canonical text forms before persistence and after retrieval;
- rejection of malformed/noncanonical stored values rather than silent normalization.

**Repository/domain layer should enforce**
- cross-row equality, such as audit domain matching its parent operation;
- allowed status transitions and compare-and-swap behavior;
- atomic composition of operation, alias and audit changes;
- immutable receipt identity/checksum/history validation;
- AuthorizationFence version CAS and fail-closed missing/stale behavior.

**Why**
- SQLite CHECK constraints are appropriate for deterministic row-local invariants.
- Canonical UUID/timestamp parsing is clearer and less error-prone in the typed adapter than in complex SQL string expressions.
- Cross-row and transition rules require knowledge of other rows/current state and must be enforced transactionally by the repository/domain contract.

**Boundary**
- A SQL CHECK may reinforce an adapter invariant when its expression is simple, deterministic and proven equivalent, but it must not become stricter than the approved Python model.
- Do not add timestamp chronology checks deferred by O308-01.
- Do not rely on adapter validation alone for uniqueness, FK integrity, or row-local constraints that the database can enforce.
- Exact CHECK expressions are intentionally not authored in G314.

## 9. O314-07 — partial-index predicates and naming policy

**Recommended Option A**

Preserve the exact G301 logical indexed columns and order. For the two partial indexes in G301:
- workflow index: index workflow_id only for rows where workflow_id is not NULL;
- generation index: index (generation_id, domain, status) only for rows where generation_id is not NULL.

Use explicit IS NOT NULL predicates. Do not add extra status/domain filters or change indexed column order without query evidence and a separate review.

Recommended deterministic names:
- idx_<table>_<column> for ordinary indexes;
- idx_<table>_<columns>_where_<column>_not_null for partial indexes;
- primary/unique constraints use their table-level key declarations; do not create redundant duplicate indexes.

For the two partial indexes, the resulting names should follow:
- idx_external_operations_workflow_id_where_workflow_id_not_null
- idx_external_operations_generation_id_domain_status_where_generation_id_not_null

For other G301 indexes, apply the same naming rule to the exact table and ordered columns recorded in G313 §6.

**Why**
- Explicit predicates make the partial-index population auditable.
- Deterministic names support schema fingerprinting and readiness checks.
- Preserving G301 order avoids changing the intended access path based on guesswork.

**Boundary**
- Query-plan/cardinality validation remains open because the actual target database and representative data are unavailable.
- Do not claim that an index is optimal based only on its declaration.
- No additional indexes are authorized by this naming decision.

## 10. Choices intentionally not resolved by G314

The following remain outside this bounded packet:
- migration_key slug maximum length and exact grammar beyond O310's approved format;
- exact schema_version upper bound declaration and runner-supported version allowlist;
- exact schema fingerprint algorithm and canonicalization;
- migration runner lock, backup/restore and uncertain-commit recovery;
- exact artifact file format beyond O310's single immutable payload file boundary;
- legal retention, deletion, hold and access policy;
- HMAC key lifecycle;
- actual SQLite target schema/data and bootstrap reconciliation;
- SQLite and PostgreSQL transaction/DDL atomicity evidence;
- PostgreSQL physical parity and concurrency acceptance.

G304 remains BLOCKED: no safe offline SQLite copy is available. Production SQLite, Infrlo and Neon production are not substitutes.

## 11. Owner response format

Please approve or correct the seven recommendations by ID. A concise response such as “Утверждаю O314-01..O314-07” approves only the design choices recorded in §§3–9.

If one or more recommendations are not accepted, identify the relevant O314 ID and the desired alternative. Unmentioned IDs are not treated as approved when approval is partial.

## 12. Permission boundary and non-actions

G314 does not authorize:
- executable SQL, DDL, migration payload or schema authoring;
- migration runner, adapter, repository, trigger or capability implementation;
- test authoring/execution, compilation or GitHub Actions;
- SQLite/PostgreSQL/Neon/Infrlo/production access;
- source-code, test, schema or runtime changes;
- Telegram/provider calls;
- deployment, merge or PR workflow changes.

No database was opened, no SQL was executed, no source or test files were changed, and no tests, compilation, Actions, runtime or production operation was performed.

## 13. Next safe step

Obtain the owner's explicit decision on O314-01..O314-07. After the decisions are recorded, continue documentation-only review to produce a separate exact-DDL authoring approval packet. DDL authoring and all implementation/execution stages require separate explicit approval.
