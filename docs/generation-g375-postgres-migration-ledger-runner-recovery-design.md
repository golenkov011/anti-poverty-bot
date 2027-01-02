# G375 — PostgreSQL migration ledger, runner and recovery design

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: f29326922a03905e24789910c3bfa13130f6a6e4
Type: design contract only; no executable migration/runner implementation.

## 1. Purpose and authority

G375 resolves the next design dependency identified by G372-A and G374: PostgreSQL-specific physical semantics for immutable migration receipts, serialization of migration execution, and recovery after an unknown commit outcome.

Authority:
- G372-A O372A-01..08 are approved design decisions.
- G372-A Section 3.1 requires a dedicated schema_migrations metadata table, stable never-reused migration key, SHA-256 over exact immutable UTF-8/LF artifact bytes, monotonic resulting schema version, immutable successful receipt, and atomic schema transition + receipt where PostgreSQL DDL transaction semantics prove atomicity.
- The SQLite artifact migrations/sqlite_external_operation_schema_v1.sql is useful logical precedent only. Its SQLite trigger syntax and physical DDL are not copied.
- G374 supplies one PostgreSQL DDL artifact but does not assign a migration key/version or authorize execution.

This document is a design contract, not implementation approval. It does not authorize DDL for the ledger, runner code, target inspection, test execution, database access, migration execution, bootstrap, runtime wiring, merge or deployment.

## 2. Design objectives and invariants

The migration system must make the following states distinguishable without guessing:

1. Not applied: no successful receipt exists and the live schema matches the exact expected predecessor.
2. Applied: one exact immutable receipt exists and the live schema matches the expected post-migration contract.
3. Conflict: a migration key/version is already associated with different immutable content or ordering.
4. Unknown / needs review: the commit outcome or schema state cannot be proven from authoritative evidence.

Required invariants:
- One migration runner at a time per database/schema.
- A migration key is globally stable and never reused for different bytes.
- A resulting schema version is positive, unique and strictly greater than the current version.
- The receipt checksum identifies the exact bytes that were executed, not normalized SQL text.
- A successful schema transition and its receipt commit atomically in one PostgreSQL transaction.
- No successful receipt is written before the complete migration artifact has executed.
- Receipts cannot be updated or deleted by the normal runner or application.
- A retry never replays a migration merely because a client lost the commit response.
- Startup/readiness never runs migrations or repairs schema.
- Any ambiguous state fails closed; no automatic destructive repair or guessed rollback.

## 3. Proposed ledger contract

### 3.1 Logical record

Retain the SQLite ledger's logical four-field shape for initial cross-backend parity:

| Field | Proposed PostgreSQL type | Required contract |
|---|---|---|
| migration_key | TEXT | Primary key; nonempty, trimmed, stable, never reused |
| checksum | TEXT | Lowercase hexadecimal SHA-256, exactly 64 characters |
| applied_at | TEXT | Canonical UTC timestamp written by the runner |
| schema_version | BIGINT | NOT NULL, positive, UNIQUE, monotonic resulting version |

Use TEXT with explicit length and lowercase-hex validation rather than CHAR(64), avoiding CHAR padding semantics. Do not store a second checksum of normalized SQL.

The successful receipt is immutable. No mutable running row belongs in this table. In-flight execution state is represented by the PostgreSQL transaction and its lock; if that transaction disappears before commit, neither DDL nor receipt should survive.

### 3.2 Key and version registry

- Migration keys use a documented grammar and are assigned once in source control before an artifact is eligible for execution.
- A proposed grammar is gNNN_lowercase_slug, with the generation number and slug reviewed before implementation. It is not yet a committed key for G374.
- Migration files are append-only after first execution. Corrections require a new migration key and a new resulting schema version; never edit bytes behind an applied key.
- Each artifact declares exactly one expected predecessor version and one resulting version. The runner requires current version = expected predecessor and resulting version = expected predecessor + 1 for the initial linear chain.
- No gaps, downgrades, duplicate resulting versions or out-of-order execution.
- An empty ledger means schema version zero only if the isolated target's baseline schema has been independently proven to be the exact version-zero baseline. An empty ledger alone is not proof that the database is empty or safe to initialize.

### 3.3 Constraints and immutability

Candidate PostgreSQL constraints:
- primary key on migration_key;
- unique constraint on schema_version;
- checksum format CHECK for exactly 64 lowercase hexadecimal characters;
- key format/nonblank CHECK;
- positive schema version CHECK;
- NOT NULL on all fields.

Immutability must be enforced in layers:
1. a PostgreSQL BEFORE UPDATE OR DELETE trigger raises an exception;
2. the normal migration runner role receives SELECT and INSERT only on the ledger, not UPDATE/DELETE;
3. the application runtime role receives SELECT only (or no access if readiness uses a narrower view);
4. table ownership and superuser credentials are never given to the bot runtime.

A trigger is not an absolute security boundary against a superuser or table owner who can disable/drop it. The security model must explicitly keep those credentials outside runtime and normal operational automation. No TRUNCATE privilege is granted to runtime roles.

## 4. Runner transaction and serialization contract

### 4.1 Exact target verification before mutation

The manually invoked runner must not infer its target from application DATABASE_URL, STORAGE_BACKEND, Neon project name or a branch label.

Before opening a write transaction:
- receive an explicitly configured isolated-target identity from the operator;
- connect only through an injected connection factory;
- read server-side identity metadata (host/address where available, database name, current role, schema);
- compare all required identity fields against an exact owner-approved allowlist;
- reject production hostnames, production database names, unknown hosts, unexpected roles and unexpected schema;
- fail before any DDL if identity cannot be proven.

Connection strings, credentials, raw host secrets and personal identifiers must not appear in logs or receipts. Target identity checks are defense in depth, not a substitute for the owner's explicit target approval.

### 4.2 One global migration lock

Use a PostgreSQL transaction-scoped advisory lock for one fixed application/schema lock namespace. The key must be a stable documented constant, not derived from untrusted input or a migration key.

Recommended sequence:
1. connect to the verified isolated target;
2. begin one explicit transaction;
3. acquire pg_advisory_xact_lock(namespace, key);
4. read ledger rows and schema version under that lock;
5. validate the exact migration key, checksum, predecessor and resulting version;
6. execute the immutable artifact;
7. insert its successful receipt;
8. commit exactly once.

The transaction-scoped lock is released automatically on commit, rollback or server-side connection termination. A second runner waits or exits with a bounded "migration already in progress" result; it never runs concurrently.

Do not use a process-local mutex: it cannot coordinate separate workers/hosts. Do not use a session lock without a separately proven cleanup contract.

### 4.3 Atomicity

PostgreSQL supports transactional DDL for the statements in the G374 fence artifact. The implementation must still reject statements that cannot run inside a transaction (for example, commands requiring a non-transactional execution mode) unless a separately approved multi-phase protocol is designed.

The migration artifact and receipt INSERT must be in the same transaction. If any statement or receipt constraint fails, rollback the whole transaction. No receipt is inserted on a partial or failed artifact.

The runner must not call external services, send Telegram messages, or perform any non-transactional side effect while the migration transaction is open.

## 5. Unknown commit outcome and recovery

A network loss or driver exception during COMMIT is not a failure proof. The runner must report OUTCOME_UNKNOWN, close the failed connection best-effort, and must not automatically retry the artifact on that connection or another connection.

Recovery is a separate read-only reconciliation after reconnecting to the same exact verified target and reacquiring the migration lock:

| Receipt evidence | Schema evidence | Result |
|---|---|---|
| Exact key + checksum + resulting version exists once | Expected post-migration structure matches | APPLIED_CONFIRMED; do not rerun |
| No receipt for the key/version | Exact predecessor structure and predecessor ledger state match | NOT_APPLIED_CONFIRMED; a separately authorized operator may retry |
| Same key exists with another checksum/version | Any | CONFLICT_NEEDS_REVIEW; never overwrite |
| Same version exists under another key | Any | CONFLICT_NEEDS_REVIEW |
| Exact receipt exists | Post-migration structure is missing or mismatched | NEEDS_REVIEW; never rerun or repair automatically |
| No receipt | Schema contains some/all post-migration objects, or cannot be proven to be exact predecessor | NEEDS_REVIEW; no automatic cleanup |
| More than one row violates key/version uniqueness assumptions | Any | NEEDS_REVIEW |

Because DDL and receipt are atomic in one transaction, a committed receipt without its corresponding committed DDL should be impossible under the supported migration contract. If observed, treat it as corruption or out-of-band modification, not as permission to repair.

A missing receipt is not enough by itself to prove that no DDL ran. The recovery path must compare the complete expected predecessor structure and relevant ledger state. Never drop partially created objects just to make a retry possible.

The recovery report contains only aggregate, non-secret evidence: target identity alias, migration key, expected/current version, receipt match state, schema fingerprint match state, and final disposition. Do not log connection URLs, SQL parameter values, user IDs, payment data or raw provider references.

## 6. Artifact integrity and schema verification

Before execution:
- read the migration artifact as raw bytes;
- reject UTF-8 BOM, invalid UTF-8 and non-LF line endings;
- calculate SHA-256 over the exact bytes;
- compare it with the source-controlled expected checksum supplied by the release manifest;
- reject any checksum mismatch before opening the write transaction;
- ensure the migration key is not already assigned to different bytes.

Do not hash a decoded/reformatted/re-serialized SQL string. No line-ending conversion, whitespace normalization, templating or environment interpolation is permitted after checksum calculation.

After execution/recovery:
- verify required objects, columns, data types, nullability, constraints, indexes and trigger/function definitions against a source-controlled schema contract;
- use catalog queries that are read-only and scoped to the approved schema;
- produce a deterministic structural fingerprint from canonicalized catalog facts, not raw server-generated DDL text;
- compare the fingerprint with the expected migration contract;
- a mismatch is a review state, not an automatic migration repair.

The exact fingerprint serialization/versioning algorithm is a separate implementation contract and must be fixed before the runner is coded.

## 7. Startup readiness boundary

Normal application startup may perform a read-only readiness check only:
- connect using the explicitly configured runtime role;
- read the required schema migration receipts;
- verify required migration keys/checksums/schema versions;
- verify the expected schema contract with read-only catalog queries;
- verify the ten-capability USER_DATA schema prerequisites as one complete set.

Readiness must not:
- create or alter any table, index, function or trigger;
- seed or rewrite Authorization Fence rows;
- repair missing/mismatched receipts;
- run migrations or bootstrap;
- infer consent from legacy records.

If any required receipt or structural element is absent, duplicated, mismatched or unreadable, readiness fails closed and protected USER_DATA workflows remain unavailable. No partial capability set may be exposed.

## 8. Proposed runner result contract

The runner should return one explicit result code and safe metadata, never a generic success/failure boolean:

- APPLIED_CONFIRMED: transaction committed and exact receipt/schema postcondition verified.
- ALREADY_APPLIED: exact immutable receipt and schema postcondition already match; no SQL replay.
- NOT_APPLIED_CONFIRMED: exact predecessor state proven; no mutation occurred in this invocation.
- OUTCOME_UNKNOWN: commit response lost or transaction result cannot be established.
- CONFLICT_NEEDS_REVIEW: key, checksum, version or ordering conflict.
- NEEDS_REVIEW: target, schema or recovery evidence is incomplete/inconsistent.
- TARGET_REJECTED: exact isolated target identity did not pass the allowlist.

The CLI exits nonzero for every result except APPLIED_CONFIRMED and ALREADY_APPLIED. A retry decision is an explicit operator action after reconciliation, never an automatic branch from an exception handler.

## 9. Required implementation/test matrix

Before any migration code can be considered complete, focused tests must cover at least:

1. Exact raw-byte SHA-256; BOM, invalid UTF-8 and CRLF rejection.
2. Stable key grammar; same key/different checksum conflict.
3. Duplicate schema version and non-monotonic version rejection.
4. Exact predecessor required; empty ledger not assumed to mean empty DB.
5. Two concurrent runners serialize through the same transaction advisory lock.
6. DDL failure rolls back and leaves no receipt.
7. Receipt insert failure rolls back DDL.
8. Successful DDL + receipt commit exactly once.
9. Commit connection loss yields unknown, with no automatic replay.
10. Recovery exact receipt + exact post-schema => applied confirmed.
11. Recovery no receipt + exact predecessor => not applied confirmed.
12. Partial schema/no receipt => needs review; no DROP/repair.
13. Receipt/schema mismatch => needs review.
14. Trigger rejects UPDATE/DELETE; role grants deny mutation and TRUNCATE.
15. Target allowlist rejects production/unknown target before DDL.
16. Readiness is read-only and fails closed on any missing/mismatched dependency.
17. No logs contain URLs, credentials, user IDs, payment data or raw provider references.

Tests must use a disposable PostgreSQL instance explicitly approved for that purpose. Fake-driver tests alone cannot prove advisory lock semantics, transactional DDL behavior, privilege enforcement or actual catalog fingerprints.

## 10. Separate approval gates and next sequence

This G375 design does not authorize implementation. The following gates remain separate:

A. Owner approves this PostgreSQL migration-ledger/runner/recovery contract.
B. Owner approves the exact ledger DDL and immutable G374 migration key/version/checksum manifest.
C. Owner names and approves one exact isolated disposable PostgreSQL target for read-only inspection.
D. Owner separately approves migration execution against that target, including backup/recovery protocol and exact checksum.
E. Owner separately approves implementation of the runner/readiness code and test matrix.
F. Production target, production backup/restore, runtime backend switch, payment enablement, merge and deployment each require separate review/approval.

Recommended next implementation order after those gates:
1. ledger DDL + structural contract tests;
2. migration artifact manifest/checksum contract;
3. target-verification boundary and advisory-lock transaction runner;
4. unknown-outcome reconciliation and read-only schema fingerprint;
5. startup readiness capability;
6. isolated PostgreSQL integration/concurrency/privilege tests;
7. separate review of the complete migration chain and USER_DATA adapter prerequisites.

No G374 migration key is assigned by this document. Do not infer one from the generation number until gate B is approved.
