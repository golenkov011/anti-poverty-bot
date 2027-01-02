# G309 — WP-A2 migration runner, immutable migration ledger and read-only readiness design

Date: 2026-12-24
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline HEAD: fce77e37d4773ddabc97a7b20cdb1dc67b636db5
Review type: documentation-only design; no SQL, code, tests or database operations.

## 1. Purpose and authority

G309 consolidates the migration boundary from G302/G305, the five-table logical contract from G301, the bootstrap matrix from G306, the conformance findings from G307 and the approved owner decisions from G308.

It defines a proposed lifecycle for a future manually invoked migration runner and a separate read-only application readiness check. It does not create an implementation specification that may be executed without further review.

Owner decisions incorporated:
- O300-01..08: approved five-table logical domain model and fail-closed fence semantics.
- O308-01 Option A: preserve the current Python timestamp acceptance contract; do not add chronological CHECK constraints for updated_at, completed_at or delivered_at unless a separate model/adapter contract change is approved.
- O308-02 Option A: use a dedicated schema_migrations metadata table with migration_key, checksum, applied_at and schema_version; unique migration_key; immutable application receipt; this is platform migration bookkeeping and not a sixth O300 domain table.

The exact DDL, indexes, SQLite/PostgreSQL mappings, checksum encoding, transaction semantics and runner implementation remain subject to a separate review and explicit implementation approval.

## 2. Current baseline and source facts

The branch HEAD at this design review is fce77e37d4773ddabc97a7b20cdb1dc67b636db5.

Relevant reviewed artifacts:
- G301 — SQLite logical schema specification; blob SHA d1e2c09d87d7afe4f1e316b7fc160a3f0afc0b09.
- G302 — migration boundary and fence bootstrap inventory; blob SHA b6eac9e503368cab763d286db35d331e3354da64.
- G305 — whole-repository persistence census; blob SHA 73e6b8fc44a91a2a020d041e3edbb8b7a3155c0d.
- G306 — AuthorizationFence bootstrap source matrix; blob SHA c93fbb36190928bdec3a38d72073562d8334f5f8.
- G307 — model/schema round-trip audit; see branch document history.
- G308 — owner decisions; blob SHA f871e4e836c4abbede53a7bb2cb76584f8552bbb.

Source-derived facts:
1. Current application startup calls init_db() and init_commercial_db(); these perform table creation and legacy additive/backfill work.
2. G300 requires the five new domain tables to be created only by a separately approved migration, not routine startup initialization.
3. No dedicated migration runner or migration ledger was found in the reviewed runtime source.
4. Existing generation migration planners are not a database migration runner.
5. The 24-table direct user_id inventory is a source-derived candidate population only. Actual target schema, row counts, invalid IDs, recovery-owner ambiguity and pre-existing fence rows are unknown.
6. No offline SQLite copy is available. G304 remains blocked. The live production database is not a substitute.
7. Current production backend selection and configuration must not be changed as part of this design.

## 3. Separation of responsibilities

Three independent responsibilities must remain separate.

### 3.1 Migration authoring

A versioned migration artifact defines one reviewed schema transition. It must be immutable after approval and have a stable migration_key and checksum.

It may contain DDL and, where separately specified, bounded data transformation/bootstrap steps. It is not imported by application startup.

### 3.2 Migration runner

A manually invoked operational entrypoint validates the exact target, migration history, backup and preconditions; applies only approved artifacts; writes one immutable receipt per successful migration; and performs post-migration aggregate checks.

The runner must never choose a target implicitly, create a missing database, infer production permission, or fall back to another database path.

### 3.3 Application readiness

Normal application startup may perform a read-only readiness check. It may inspect schema and migration metadata but must not:
- create or alter tables/indexes;
- insert or update migration receipts;
- backfill or unblock AuthorizationFence rows;
- repair or normalize legacy data;
- execute migrations or run migration recovery.

Readiness is a gate, not a repair mechanism. Not-ready means protected workflows remain unavailable/fail closed.

## 4. Migration ledger contract

### 4.1 Approved logical shape

The dedicated metadata table is named schema_migrations and is separate from the five O300 domain tables.

Approved fields:
- migration_key — stable unique identity of one migration artifact;
- checksum — digest of the exact approved artifact representation;
- applied_at — canonical UTC time at which the migration transaction was successfully applied;
- schema_version — resulting logical schema version.

Approved constraints:
- migration_key is unique;
- a successful application receipt is immutable;
- migration history must not be silently rewritten or deleted.

The exact SQL types, nullability, primary key, checksum algorithm/encoding, timestamp representation and schema_version rules are not yet approved as DDL.

### 4.2 Migration identity and checksum proposal

Recommended design for a later owner review:
- migration_key is a stable, human-readable, never-reused identifier (for example, a date/sequence plus a short purpose); it is not derived from mutable file path alone.
- checksum is SHA-256 over the exact canonical UTF-8 bytes of the approved migration artifact. The canonicalization rule must be fixed before implementation; do not normalize line endings or whitespace at runtime unless that exact transformation is part of the approved checksum contract.
- one migration_key maps to exactly one checksum.
- an existing migration_key with the same checksum is already applied and may be treated as an idempotent no-op only after verifying the complete receipt and expected resulting schema.
- an existing migration_key with a different checksum is a hard integrity conflict. Runner stops; it must not overwrite the receipt, accept the new content or attempt automatic repair.
- an unknown applied migration_key, unsupported schema_version, duplicate version transition or unexpected history gap is a hard stop.
- applied_at is written only as part of the successful migration transaction, not at preflight start.

These are design recommendations for owner review, not additional owner-approved DDL.

### 4.3 Receipt immutability

The runner must not update a successful receipt in place. A correction is represented by a new forward migration with a new migration_key, after review.

A failed migration must not leave a success receipt. If the platform cannot guarantee atomicity between schema changes and receipt insertion, that platform's execution protocol must use a separately reviewed recovery marker/protocol; it must not claim atomic application.

Do not introduce a mutable status column in schema_migrations without a separate design decision. Attempt logs, if needed, belong in restricted operational logs and must not contain secrets, user IDs, payment references or payloads.

## 5. Migration artifact lifecycle

Proposed state machine:

1. DRAFT — artifact is being authored; cannot be run.
2. REVIEWED — schema/data effects, source baseline, backup, rollback/forward-fix and readiness expectations reviewed.
3. APPROVED — owner approved exact artifact checksum, target class and execution scope.
4. APPLIED — runner verified successful application and committed the immutable receipt.
5. SUPERSEDED — a later migration replaces or extends behavior; original receipt remains unchanged.

Only APPROVED artifacts may be applied. Editing any byte after approval invalidates the approval and requires a new review/approval.

The artifact package must include:
- stable migration_key;
- exact artifact checksum and encoding rule;
- from_schema_version and to_schema_version;
- supported backend(s);
- required preconditions and source baseline fingerprints;
- DDL and bounded data transformation description;
- expected post-schema fingerprint;
- expected aggregate-only data reconciliation;
- failure/restore or forward-fix instructions;
- explicit statement of whether the migration is transactional on each supported backend.

No migration artifact is created by G309.

## 6. Runner preflight contract

Before any write, a future runner must establish all of the following:

### 6.1 Target identity
- backend is explicitly supplied;
- exact database path/connection target is explicitly supplied and independently allowlisted;
- configured application backend and selected migration backend agree;
- a missing SQLite file is an error, not permission to create a new empty database;
- unknown, production or shared targets are refused unless the exact target class and action have separately approved authorization;
- no fallback to DATABASE_URL, SQLITE_DB_PATH, relative users_data.db or another backend occurs silently.

### 6.2 Process exclusion
- all application and worker writers are stopped or excluded by an independently verified maintenance lock;
- a migration lock is acquired using a reviewed cross-process mechanism;
- concurrent runner invocations are refused;
- the lock is released safely on success and failure.

The exact lock implementation and proof are open design items; a process-local mutex is not sufficient.

### 6.3 Backup and recovery
- database file identity, WAL mode and durability behavior are established;
- a consistent SQLite backup is taken using a SQLite-safe mechanism while writers are stopped;
- backup integrity is verified before migration;
- backup hash/size and restore instructions are recorded in restricted operational evidence;
- RPO/RTO, backup region and retention remain explicit open owner/operations decisions.

A raw file copy during active WAL writes is not acceptable evidence of a consistent backup.

### 6.4 Schema and history
- current schema fingerprint is read and compared with an explicitly supported predecessor;
- schema_migrations is either absent on the approved initial transition or matches the approved ledger contract;
- every existing receipt is checked for migration_key uniqueness, checksum format, supported schema_version and known artifact identity;
- unknown or altered history stops the runner;
- target is not modified during preflight.

## 7. Apply and postcondition contract

### 7.1 Apply phase

Only after a separate implementation and execution approval:
- acquire the reviewed migration lock;
- re-check target identity and preflight evidence immediately before writes;
- apply one approved migration artifact at a time;
- use one reviewed transaction boundary where the backend guarantees the required DDL/data atomicity;
- create the schema_migrations receipt in the same transaction as the schema transition where supported;
- never include application startup initializers in the migration execution path;
- never call Telegram, payment, AI or other external providers from a migration;
- never print raw user IDs, charge IDs, tokens, credentials or application payloads.

Backend-specific DDL transaction guarantees must be documented. SQLite and PostgreSQL are not assumed equivalent merely because their logical schemas correspond.

### 7.2 Postconditions

After the apply transaction completes, the runner performs read-only verification:
- expected schema fingerprint matches exactly;
- all expected tables, columns, indexes and constraints exist;
- foreign-key/integrity checks pass where applicable;
- exactly one matching immutable receipt exists for the migration_key/checksum;
- schema_version equals the artifact's declared resulting version;
- fence bootstrap reconciliation, if included in the approved artifact, has zero missing candidate fences, zero invalid new fences and zero automatically unblocked fences;
- aggregate counts reconcile without exposing row-level identifiers.

Any mismatch leaves the application not-ready and requires operator review. No automatic repair, deletion of migration history or automatic unblocking is permitted.

## 8. Read-only readiness contract

Readiness runs independently of the migration runner and is safe to invoke at application startup.

It reports a typed result, not a repair plan. At minimum:

| Check | Ready condition | Failure behavior |
|---|---|---|
| Backend identity | Actual backend matches explicit application configuration | Not ready; no fallback |
| Required schema | All five O300 tables and required objects exist | Not ready |
| Schema fingerprint | Exact supported fingerprint; no unknown drift | Not ready |
| Migration ledger | Required schema_migrations exists and history is known/consistent | Not ready |
| Migration version | Exactly one supported resulting schema version | Not ready |
| Constraints/indexes | Required PK/FK/UNIQUE/CHECK/index definitions match approved artifact | Not ready |
| SQLite FK enforcement | Session reports foreign_keys enabled and verified | Not ready for protected writes |
| Fence coverage | Schema readiness only; per-user missing fence still fails closed at authorization boundary | No implicit row creation |
| Transaction capability | Runtime composition is explicitly built for the same approved backend/session | Not ready |
| Bootstrap state | No migration/backfill attempted by readiness | Any write attempt is a design defect |

Readiness must not report the entire product ready merely because the five tables exist. Adapter availability, same-session capability composition, lock ownership, runtime wiring and WP01-D concurrency acceptance are separate gates.

A missing per-user fence remains fail-closed even when global schema readiness is true.

## 9. Failure, rollback and recovery

- Before the first write, any failed precondition exits without modifying the target.
- For a transactionally atomic migration, a failed transaction must leave neither partial schema changes nor a successful receipt.
- If a backend cannot guarantee this, the migration must define a platform-specific recovery protocol before approval.
- Never delete migration receipts to force a rerun.
- Never edit a previously applied migration.
- Never automatically drop new domain tables as a rollback if any application process may have observed or written them.
- Prefer a reviewed forward-fix or a verified restore from the pre-migration backup.
- After uncertain commit outcome, inspect the target read-only and reconcile the exact migration_key/checksum/schema fingerprint before retry. Do not blindly replay.
- Any unknown state leaves the application not-ready.

## 10. Bootstrap integration boundary

The AuthorizationFence bootstrap design from G302/G306 remains applicable:
- candidate population is the union of distinct positive user_id values from the 24 source-declared tables, subject to fresh source and target-schema verification;
- legacy NULL/invalid recovery owners are blockers unless resolved by the exact unique mapping rule already specified;
- every newly created fence is version 0, blocked, reason NULL;
- existing fence rows are never overwritten or unblocked;
- consent history does not authorize automatic unblocking;
- only aggregate reconciliation is emitted.

The source-level 24-table set is not proof of actual target completeness. G304 remains blocked without a safe offline database copy. No actual population, count, schema version, existing fence state or backup state is known.

Bootstrap DML must be separately identified in the approved migration artifact and included in its checksum. It must not be hidden inside a routine startup hook or an unreviewed "repair" command.

## 11. Cross-backend boundary

The approved ledger concept has a PostgreSQL analogue, but this document does not approve or define production PostgreSQL DDL or execution.

Before PostgreSQL support:
- define exact type/constraint parity;
- establish transaction and DDL atomicity behavior;
- define a database-level migration lock and lock-loss behavior;
- verify concurrent runner exclusion;
- test transaction rollback and ambiguous commit recovery on an isolated database;
- prove read-only readiness does not mutate schema or ledger;
- review isolation, permissions and backup/restore separately.

Do not change STORAGE_BACKEND, DATABASE_URL, Neon branches, production environment or Infrlo configuration under this design.

## 12. Open decisions and evidence still required

The following remain unresolved and must not be guessed:
1. Exact DDL and constraints for schema_migrations.
2. Exact checksum canonicalization and migration_key naming policy.
3. Schema_version semantics and supported version transition rules.
4. Exact migration artifact format and packaging.
5. Exact cross-process migration lock.
6. Actual target SQLite schema, path, WAL and backup state.
7. Exhaustive actual target user population and recovery-owner anomalies.
8. Legal retention/hold/deletion rules for fences and audit records.
9. HMAC key lifecycle and operational secret ownership.
10. PostgreSQL DDL/transaction/lock equivalence and isolated concurrency evidence.
11. Exact readiness runtime composition proof.
12. RPO/RTO and restore approval.

## 13. Next safe sequence

1. Review G309 for design consistency with G301/G302/G306/G308.
2. Prepare a compact owner decision packet only for any genuinely new normative choices; do not reopen O308.
3. Keep G304 blocked until an offline SQLite copy is available and a separate read-only inspection scope is approved.
4. After the relevant owner decisions and evidence exist, prepare a separate exact DDL/migration authoring approval packet.
5. Request separate approvals for migration implementation, isolated test authoring/execution, adapter/runtime integration and any environment-specific execution.
6. Keep production, Neon and Infrlo unchanged until separately approved.

## 14. Non-actions and permission boundary

This document is documentation-only. It does not authorize:
- SQL/DDL or migration code;
- test authoring/execution or compilation;
- GitHub Actions;
- SQLite/PostgreSQL/Neon/Infrlo/production access;
- adapter/repository/capability implementation;
- runtime wiring or application startup changes;
- Telegram/provider calls;
- deployment, merge or PR workflow changes.

No database was opened, no SQL was executed, no tests or compilation were run, and no production or environment changes were made.
