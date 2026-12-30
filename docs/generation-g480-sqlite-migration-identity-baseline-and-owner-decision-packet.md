# G480 — SQLite migration identity, baseline and owner decision packet

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Source baseline: 3a1b057a81e3441ab74c55d9358f65e714761740
Related approvals: O308-02, O310-01..05, G376, G477/O477-04

## 1. Purpose

G480 resolves a narrow source-level conflict that blocks safe implementation of the approved reminder source-revision migration.

G477/O477-04 is approved: the three source revision counters must be delivered through an additive versioned migration, using the approved migration identity/checksum model, with read-only startup readiness and fail-closed behavior.

The active branch contains an existing SQLite 0→1 migration artifact whose key is unassigned, plus later migration identity decisions and a separately approved PostgreSQL ledger/key. The current artifacts do not form one unambiguous cross-backend identity chain.

This packet asks only for the minimum additional owner decision needed to author the SQLite baseline and revision migration without rewriting immutable artifacts or inventing applied history.

## 2. Source facts

The following files were inspected on the active integration branch at 3a1b057a81e3441ab74c55d9358f65e714761740:

1. `migrations/sqlite_external_operation_schema_v1.sql`
   - Declares SQLite schema transition 0→1.
   - Creates `schema_migrations` with migration_key, checksum, applied_at and schema_version.
   - Creates the ExternalOperation and AuthorizationFence schema.
   - Its header explicitly says the migration key is intentionally unassigned.
   - It contains no migration receipt insert and does not implement a runner/transaction wrapper.
2. `migrations/sqlite_external_operation_schema_v1.sha256.md`
   - Pins the exact artifact SHA-256 as `611ecd2774083065c4eacace61c2417867bfc85e733bf009a573320bfabf5835`.
   - Explicitly says the digest note is not a migration receipt and does not claim execution or atomicity.
3. G310/G311:
   - O310-01 approved stable readable migration keys in the form `YYYYMMDD_NNN_short_slug`.
   - O310-02 approved SHA-256 over exact immutable UTF-8/LF bytes.
   - O310-03 approved a continuous monotonic resulting schema-version chain from 0.
   - O310-04 approved ledger + first domain schema + receipt in one transaction where backend atomicity is proven.
   - O310-05 approved fail-closed history conflicts and no automatic repair.
4. G376:
   - The owner later approved the exact PostgreSQL ledger DDL and the exact G374 key `g374_user_authorization_fence`, predecessor 0 and resulting version 1.
   - The PostgreSQL ledger DDL enforces key grammar `gNNN_lowercase_slug`.
   - G376 explicitly limits approval to the exact PostgreSQL artifacts and does not authorize execution.
5. The SQLite ledger DDL has no corresponding key-format CHECK. Its existing artifact is therefore not structurally aligned with the PostgreSQL ledger's G376 key grammar.
6. No SQLite migration manifest/runner or SQLite applied receipt is present in the repository. No actual database history can be inferred from source files.
7. The existing startup initializers are schema-changing and are not an acceptable replacement for a migration runner or read-only readiness check.

## 3. Conflict and risk

There are two incompatible key conventions in approved source artifacts:

- O310-01: `YYYYMMDD_NNN_short_slug`;
- G376 PostgreSQL ledger: `gNNN_lowercase_slug`, with the exact G374 key approved later.

The G376 key is an exact later approval for the PostgreSQL G374 artifact. It does not explicitly state that the O310 universal format is replaced for all future SQLite and PostgreSQL migrations.

The SQLite 0→1 artifact has no key. Assigning it a date-form key would follow O310 but would not be accepted by the current PostgreSQL ledger grammar. Assigning a gNNN key would match G376 but would contradict O310-01 for new migrations.

A second issue is that source control cannot establish whether the SQLite 0→1 artifact was ever applied to any database. It must not be treated as applied, nor can a 1→2 revision migration be assumed safe for an unknown target.

No database was accessed. The actual SQLite schema and migration history remain unknown.

## 4. Owner decisions requested

### O480-01 — canonical migration key policy

**Recommended option A:** preserve O310-01 as the canonical format for new migrations across backends: `YYYYMMDD_NNN_short_slug`.

Treat the exact G376 key `g374_user_authorization_fence` as a grandfathered, explicitly approved legacy exception for the already approved PostgreSQL artifact only. Do not edit the G376 ledger DDL or G374 artifact. For future PostgreSQL migrations, a separately reviewed forward migration would be required to expand the key grammar before date-form keys can be accepted there.

Alternative B: declare the G376 `gNNN_slug` format canonical for all future migrations and explicitly supersede O310-01. This would require an explicit owner decision and a reviewed update to SQLite migration identity/readiness contracts. Existing immutable artifacts remain unchanged.

### O480-02 — SQLite 0→1 artifact identity

**Recommended option A:** assign the existing exact SQLite artifact the first available O310-form key:
`20261230_001_sqlite_external_operation`.

Keep the SQL payload bytes unchanged; the key and exact SHA-256 remain manifest/receipt metadata outside the hashed payload. Record the artifact's already pinned digest:
`611ecd2774083065c4eacace61c2417867bfc85e733bf009a573320bfabf5835`.

The artifact remains source-approved only after this explicit identity assignment. This does not claim it was applied to any target.

Alternative B: do not assign the existing artifact; author a replacement 0→1 SQLite baseline with a new key and checksum. This duplicates an existing schema artifact and is not recommended.

### O480-03 — SQLite revision migration transition

**Recommended option A:** after the 0→1 artifact identity is approved, author one additive SQLite migration from schema version 1→2 that adds:
- `user_reminders.schedule_revision INTEGER NOT NULL DEFAULT 1`;
- `task_reminders.schedule_revision INTEGER NOT NULL DEFAULT 1`;
- `action_tasks.task_revision INTEGER NOT NULL DEFAULT 1`.

The migration must preserve existing rows at revision 1 and make new rows default to 1. It must not add triggers, a fourth counter, generic version framework or a startup repair path. Exact DDL, indexes (if any), structural tests and checksum will be presented as a separate immutable artifact for review before any execution.

This option is conditional on a supported baseline chain; it does not assert that any live or offline DB is at version 1.

### O480-04 — runtime readiness boundary

**Recommended option A:** normal startup checks read-only schema readiness for the exact supported revision contract. It must fail closed if the ledger is absent, history is unknown/conflicting, the current version is unsupported, or any of the three revision columns is absent. It must never create the ledger, apply migrations, add columns, backfill, or write receipts.

The manually invoked migration/bootstrap path remains separate. No migration execution is authorized by this decision packet.

## 5. Implementation order after approval

1. Record O480 owner decisions without modifying immutable artifacts.
2. Add a source-controlled SQLite manifest entry for the approved 0→1 artifact, if option A is approved; verify exact raw bytes and checksum.
3. Author the 1→2 revision migration as a new immutable SQL file and checksum manifest.
4. Add focused static structural tests for migration chain, exact hashes, columns/defaults and baseline semantics.
5. Implement a read-only readiness checker and tests proving it performs no DDL/DML.
6. Separate existing startup DDL/backfills from normal runtime startup in an independently reviewable slice.
7. Implement all approved writer increments and no-op behavior in their owning UoWs.
8. Only after source implementation and tests are reviewed, request separate permission for isolated disposable-database integration tests.
9. Keep production, Neon, Infrlo, Telegram, payments, merge and deployment unchanged unless separately approved.

## 6. Explicit non-actions

This packet changes no application code, test, SQL, manifest, schema, database or runtime behavior. It does not assign a migration key in executable metadata, claim a migration has been applied, or authorize database access/execution.

No tests, compile, GitHub Actions, Telegram/provider calls, deployment, merge or PR workflow were run.

## 7. Owner response format

Please approve/reject each item or approve with a change:

- O480-01: canonical key policy (A or B).
- O480-02: SQLite 0→1 identity assignment (A or B).
- O480-03: revision migration transition 1→2 (A or B).
- O480-04: read-only readiness boundary (A or B).

A concise response may be: “Утверждаю O480-01 A, O480-02 A, O480-03 A, O480-04 A.”


## 8. Owner decisions — approved 2026-12-30

The owner explicitly approved all recommended options:

- **O480-01 A — approved.** Preserve `YYYYMMDD_NNN_short_slug` as the canonical format for new migrations. The exact G376 key `g374_user_authorization_fence` remains a grandfathered exception for that already approved PostgreSQL artifact. The current PostgreSQL key grammar must be expanded by a separately reviewed forward migration before future date-form keys can be accepted by PostgreSQL.
- **O480-02 A — approved.** Assign `20261230_001_sqlite_external_operation` to the existing SQLite 0→1 artifact. Its SQL payload remains byte-for-byte unchanged; its pinned SHA-256 remains `611ecd2774083065c4eacace61c2417867bfc85e733bf009a573320bfabf5835`. This is source identity only, not an applied receipt.
- **O480-03 A — approved.** Author one additive SQLite 1→2 migration adding `user_reminders.schedule_revision`, `task_reminders.schedule_revision`, and `action_tasks.task_revision`, each `INTEGER NOT NULL DEFAULT 1`. No triggers, fourth counter, generic version framework, or startup repair.
- **O480-04 A — approved.** Ordinary startup readiness is read-only and fail-closed. It must not create migration metadata, apply DDL, backfill, repair, or write receipts.

These approvals authorize source-controlled artifacts and source implementation within the approved boundary. They do **not** authorize migration execution against any database, disposable or production, nor Neon/Infrlo access, Telegram/provider calls, deployment, merge, or Actions runs. No database state or applied migration history is inferred.
