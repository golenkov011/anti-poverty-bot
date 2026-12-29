# G403 — Startup DDL/backfill extraction and command boundary design

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G382, G383, G400 and source snapshot at G402-A commit 7ce51d3483cf629a468f0a142a6783f5534b2049
Scope: source-derived architecture, command contracts, migration/backfill classification and rollout design only. No code, tests, SQL/DDL, database access or runtime changes.

## 1. Status and authority boundary

**Status: DESIGN_ONLY — MIGRATION/STARTUP BOUNDARY PROPOSED; IMPLEMENTATION AND DATABASE OPERATIONS NOT AUTHORIZED.**

G403 responds to the G400 sequence item for separating startup schema work, compatibility migrations and data backfills from normal bot runtime.

This document does not approve:
- a PostgreSQL provider, project, branch, database, schema namespace or endpoint;
- a SQLite or PostgreSQL migration artifact, SQL payload, schema change or manifest update;
- any migration runner, CLI implementation, role, grant, credential or connection;
- a data backfill execution, production maintenance window, backup or restore operation;
- changing main.py, startup behavior, STORAGE_BACKEND, DATABASE_URL or ALLOW_LEGACY_MONEY_MIGRATION;
- enabling payments, starting a second worker, merging, creating a PR or deploying.

The current application behavior and all planned product functionality must be preserved. The purpose is to separate responsibilities and authority, not to remove tables, data, payment workflows, reminders, AI, admin recovery or other planned features.

## 2. Source facts verified on the active branch

The following facts were checked against the active integration branch source, not inferred from the default branch.

### 2.1 Normal startup call path

main.py imports init_db from storage.py and init_commercial_db from commercial_storage.py. After validating BOT_TOKEN, main() calls both initializers before creating the Telegram Bot session and before starting polling/reminder workers.

Consequences:
- every normal process start enters both initializer functions;
- both use the ordinary get_db() connection path;
- when STORAGE_BACKEND=postgres, storage.py and commercial_storage.py use the configured DATABASE_URL;
- the startup path does not currently call a separate read-only readiness checker;
- a least-privilege runtime identity will fail if startup needs schema ownership/DDL privileges.

### 2.2 Core storage initializer

storage.py::init_db():
- creates user_answers when absent;
- checks or migrates the legacy SQLite money schema;
- on PostgreSQL invokes _migrate_postgres_money_schema();
- creates diagnostic_progress;
- commits.

The PostgreSQL money migration inspects information_schema.columns with table_schema='public'. When a legacy ruble-column shape is detected and ALLOW_LEGACY_MONEY_MIGRATION=1, it may rename columns, drop defaults, update NULL values, alter types to BIGINT, set NOT NULL and restore defaults. This is a data/schema migration path, not readiness.

The SQLite legacy migration is separately guarded by ALLOW_LEGACY_MONEY_MIGRATION=1 and checks expected columns/indexes before rebuilding user_answers. It is also currently reachable from init_db() during ordinary startup.

### 2.3 Commercial storage initializer

commercial_storage.py::init_commercial_db():
- opens the ordinary get_db() connection;
- creates the 23 commercial/payment/user-data tables declared in its statements list;
- creates indexes;
- inserts task_reminders for open action_tasks that do not already have reminder rows;
- conditionally adds compatibility columns to action_tasks, user_reminders, payment_recovery_confirmations, payment_intents, subscriptions, payments and ai_usage;
- creates a partial unique index on action_tasks.supersedes_task_id;
- backfills legacy action_tasks.plan_id values;
- backfills subscriptions.last_payment_charge_id from paid payments;
- commits.

Some backfills are idempotent by conflict handling or by selecting only rows with an empty target value. Idempotency does not make them readiness checks: they still mutate data and run on normal startup. Compatibility ALTER TABLE statements are also part of this initializer.

The PostgreSQL compatibility column checks are hard-coded to table_schema='public'. G378 has not selected an approved target schema. The namespace mismatch therefore remains a blocker, not a detail to silently preserve in a new runner.

### 2.4 Existing migration artifacts do not cover the full application schema

G374/G376/G395 define a versioned PostgreSQL chain for the authorization fence, migration ledger and ExternalOperation schema. They do not constitute a complete migration history for:
- user_answers and diagnostic_progress;
- the 23 commercial tables and their indexes;
- compatibility columns currently added by init_commercial_db();
- existing-row backfills and legacy money conversion.

Do not report the G374/G376/G395 chain as proof that the full application schema is installed or current. A complete schema inventory and migration baseline are still required.

### 2.5 Existing runtime code is not yet ready for a restricted PostgreSQL role

G383 found active direct SQL paths in commercial_storage.py alongside purpose-bound capabilities. G371 found the PostgreSQL USER_DATA adapters missing. G400 therefore correctly treats runtime privilege reduction as dependent on caller migration and adapter parity, not merely on extracting CREATE TABLE statements.

G403 does not grant or claim that a restricted PostgreSQL runtime can run today.

## 3. Classify startup statements by responsibility

Every statement currently reachable from init_db()/init_commercial_db() must be assigned to exactly one category before extraction.

### Category A — versioned schema migration

Examples:
- CREATE TABLE and CREATE INDEX;
- ALTER TABLE ADD/RENAME/TYPE/DEFAULT/NOT NULL;
- creation of constraints, triggers and other schema objects.

Required properties:
- immutable, versioned artifact;
- exact raw-byte checksum;
- declared predecessor and resulting schema version;
- explicit preconditions and target identity;
- transaction/locking behavior defined per backend;
- migration receipt and postcondition verification;
- no execution as a side effect of bot startup.

### Category B — versioned data migration/backfill

Observed examples:
- seed task_reminders from open action_tasks where a reminder row does not exist;
- populate legacy action_tasks.plan_id values;
- populate subscriptions.last_payment_charge_id from paid payments;
- convert legacy ruble amounts to integer kopecks.

Required properties:
- separate version/identity from schema DDL, even if a reviewed release orchestrator sequences both;
- exact source predicate and transformation;
- idempotency key or durable completion receipt;
- precondition, row-count bounds and postcondition;
- behavior for partial completion and unknown commit outcome;
- explicit data-preservation and backup/recovery plan;
- no blind re-run of a transformation whose outcome is unknown.

A statement being repeatable is not enough. For example, an UPDATE that fills only empty values can still be dangerous if the source set or business interpretation changes between runs.

### Category C — runtime business operation

Any mutation that is part of an ordinary user action or ongoing product behavior belongs in the application capability/repository layer, not a migration command.

Examples include:
- creating or changing a user's reminder preference;
- normal task creation/rescheduling/completion;
- payment settlement and subscription state transitions;
- ordinary diagnostic progress and financial history writes.

A startup initializer must not absorb a runtime business operation merely because it was historically placed there.

### Category D — read-only readiness

Read-only checks may report:
- target identity and expected namespace;
- migration ledger and expected schema version;
- exact structural fingerprint;
- role/membership/ownership/effective privilege results;
- required bootstrap/fence state;
- required application tables/columns/indexes present;
- backend-specific connection and driver readiness.

Readiness must not create missing objects, repair data, add columns, seed rows, change defaults or advance a migration ledger. If a check cannot prove the required condition, it returns unavailable/mismatch and startup fails closed.

## 4. Proposed execution boundaries

The design uses distinct responsibilities. They may initially live in the same repository, but they must not share an implicit privilege boundary.

### 4.1 Migration/bootstrap command

Purpose:
- inspect a specifically selected target;
- display a deterministic migration plan;
- apply only approved schema migrations;
- apply separately approved data backfills;
- verify results and emit a machine-readable report.

Rules:
- manually invoked or explicitly authorized by a release operator;
- never called implicitly by main.py;
- no Telegram polling or user update processing;
- no BOT_TOKEN required;
- migration credential is supplied only to this execution context;
- target is explicit and allow-listed, never inferred from an ambient default URL;
- artifacts are read from the pinned repository revision and checked against exact checksums;
- migration lock and immutable ledger semantics are mandatory;
- no arbitrary SQL string or unreviewed migration path accepted from command-line input;
- logs never print connection strings, credentials, user data or full provider error payloads.

### 4.2 Normal bot runtime

Purpose:
- process Telegram user and admin updates through approved application capabilities;
- execute ordinary runtime DML;
- call external providers outside database transactions;
- run only those background workers explicitly enabled for the deployment.

Required startup order:
1. load configuration and validate required variables;
2. resolve the configured backend using the existing explicit STORAGE_BACKEND contract;
3. open a read-only readiness session with the runtime/readiness identity appropriate to that backend;
4. verify target identity, expected schema version and required structural/security/bootstrap results;
5. verify required runtime capabilities and schema compatibility;
6. fail closed on mismatch or unavailable checks;
7. only then construct the Telegram Bot session and start polling/workers.

Runtime startup must not call init_db(), init_commercial_db(), migration routines or backfills. The runtime identity must not own schema objects, mutate the migration ledger or have schema DDL privileges.

This is a target architecture, not a description of current behavior. No code change is made by G403.

### 4.3 Read-only inspect/verify responsibility

A read-only inspector may be a subcommand of the migration tool or a separately deployed process. It must have no write capability to application tables or migration receipts.

Its output should distinguish, rather than collapse:
- target mismatch;
- namespace mismatch;
- migration missing/out-of-order/checksum mismatch;
- structure mismatch/unavailable;
- role/security mismatch/unavailable;
- bootstrap/fence incomplete;
- runtime capability unavailable.

A single generic "database OK" boolean is insufficient for diagnosing which gate failed.

## 5. Proposed command interface contract

Names below are proposed interface names, not implemented or approved CLI syntax.

| Command | Mode | Intended behavior | Must not do |
|---|---|---|---|
| `manage_db.py inspect` | Read-only | Identify explicit target and report catalog/schema/security facts | Create schema, write ledger, seed data |
| `manage_db.py plan` | Read-only | Verify artifacts/checksums and print ordered pending actions | Execute SQL or backfills |
| `manage_db.py migrate` | Mutating, gated | Apply approved schema migration chain | Run data backfills implicitly unless separately declared and approved |
| `manage_db.py backfill <key>` | Mutating, separately gated | Execute one named, approved data migration | Run all historical repairs or infer missing rows |
| `manage_db.py verify` | Read-only | Re-check ledger, structure, role and postconditions | Repair mismatches automatically |

### 5.1 Common command contract

Every command must require:
- an explicit backend selector;
- an explicit target alias from an allow-list;
- a pinned repository revision/artifact set;
- an explicit operation mode.

For PostgreSQL, the target alias must resolve outside the command's free-form arguments to an approved provider/instance/database/schema identity and credential reference. A DATABASE_URL alone is not sufficient proof of target identity.

For SQLite, the target must resolve to an explicit database file identity. The tool must reject an unexpected path and must not silently fall back to the default users_data.db file.

Secrets must be injected through the approved deployment secret mechanism. Never accept passwords/tokens as positional command arguments or print them in plans/reports.

### 5.2 Plan output

The plan must be deterministic and reviewable. For each action it should show:
- migration/backfill key and checksum;
- category (schema vs data);
- predecessor/current/target version;
- exact artifact path;
- preconditions and expected object/row effects;
- transaction boundary and lock requirement;
- backup/restore or forward-recovery note;
- whether the action is pending, already applied, mismatched or blocked.

If an applied key has a different checksum, if the predecessor is wrong, if the target is not approved, or if a precondition is not met, execution must stop. No "best effort" continuation.

### 5.3 Execution approval

The command itself must not convert mere operator access into approval. The deployment/release process must require a distinct authorization step for the exact target and exact ordered action set. The approval record should bind:
- target identity;
- artifact revision and checksums;
- migration/backfill keys;
- expected schema transition;
- backup/snapshot identifier;
- operator identity and approval timestamp.

No such authorization mechanism is implemented or selected by G403.

## 6. Migration ledger and data-backfill receipts

The existing G376/G395 PostgreSQL migration ledger artifacts must remain immutable. Do not rewrite their SQL or reuse their keys for the rest of the application schema.

Before the full migration history can be trusted:
1. inventory every current application table, column, constraint, index, trigger and function;
2. identify which objects are covered by existing approved artifacts;
3. create new versioned migration artifacts for uncovered schema only under separate approvals;
4. establish a verified baseline for already-existing databases without falsely claiming that an uninspected database matches;
5. separately inventory and version data transformations;
6. define how a partially completed or unknown-commit migration is reconciled without replaying non-idempotent work.

Schema migration receipts and data-backfill receipts must be distinguishable. A schema version alone must not imply that historical data backfills completed.

For each data backfill, the receipt should bind:
- unique backfill key and checksum/version;
- source and target schema versions;
- exact transformation identity;
- start/completion state;
- bounded row counts or result summary;
- safe failure category;
- recovery/reconciliation status.

Do not put personal financial values, message content or full row data into the ledger. A receipt is evidence of execution, not a substitute for a backup.

## 7. Backend-specific transaction and recovery rules

### 7.1 PostgreSQL 17

- Preserve the approved PostgreSQL 17 target major decision, but do not infer an exact provider, project, branch, database, schema or role.
- Use the separately designed PostgreSQL migration ledger/runner contract only after its implementation and target gates are approved.
- DDL and its migration receipt must use the transaction/locking behavior established by the reviewed runner; do not assume every possible statement is transactional without checking PostgreSQL semantics.
- A lost connection during commit produces an unknown outcome. Reconcile the ledger and structural fingerprint before any retry.
- Do not retry a migration solely because the client did not receive a commit response.
- Namespace selection and all information_schema/catalog queries must use the exact approved schema, not hard-coded 'public'.
- Runtime readiness is read-only and must not assume migration-executor permissions.

### 7.2 SQLite

- Use an explicit database file target and an exclusive migration lock appropriate to SQLite.
- Create a verified backup before a mutating migration; confirm that backup is readable before relying on it.
- Run a migration inside the transaction mode supported by the exact SQLite operations used.
- Do not reuse PostgreSQL SQL or assume PostgreSQL locking semantics.
- Preserve the existing legacy money conversion safeguards: expected column set, unexpected index/trigger rejection, exact value conversion and explicit migration gating.
- Move the legacy conversion out of ordinary runtime startup only after a separately reviewed migration command can perform the same validation and recovery behavior.
- Do not delete, rebuild or replace existing user tables merely to simplify the new migration framework.

SQLite and PostgreSQL migration histories may share logical migration identities only if their backend-specific artifacts and checksums are explicitly versioned. Never pretend that one SQL payload is portable across both engines.

## 8. Backfill-specific treatment of currently observed operations

| Existing operation | Proposed category | Required treatment |
|---|---|---|
| Create 23 commercial tables/indexes | Schema migration | Inventory exact definitions and compare with approved artifacts; version uncovered objects |
| Create user_answers / diagnostic_progress | Schema migration | Versioned core schema artifact; no startup CREATE |
| Add compatibility columns to action_tasks, user_reminders, payment_recovery_confirmations, payment_intents, subscriptions, payments, ai_usage | Schema migration | One or more ordered schema versions with exact preconditions/postconditions |
| Create partial unique index on action_tasks.supersedes_task_id | Schema migration | Pin predicate, key columns and uniqueness behavior |
| Backfill task_reminders from open action_tasks | Data backfill | Preserve only-if-absent semantics; capture bounded counts; reconcile task state/ownership before insert |
| Backfill action_tasks.plan_id | Data backfill | Preserve legacy grouping rule; validate deterministic source grouping and only-empty-target predicate |
| Backfill subscriptions.last_payment_charge_id | Data backfill | Preserve original telegram_charge_id; use latest paid charge semantics; verify one unambiguous result per eligible subscription |
| Convert legacy ruble amounts to kopecks | Data/schema migration | Separate SQLite and PostgreSQL procedures; preserve exact validation and explicit operator approval |
| Ordinary user reminder/task/payment/AI writes | Runtime business operations | Keep in purpose-bound application capabilities, never run as startup repair |
| Read schema version/structure/security | Readiness | Read-only; report mismatch instead of repairing |

The table is a classification plan, not an executable migration specification. Exact table/column inventories, SQL payloads, data counts and transformation checksums remain to be established in separately approved work.

## 9. Rollout and failure containment

Recommended order:

1. Complete a source-only inventory of every initializer statement and map it to the four categories above.
2. Complete the full application schema/object inventory and reconcile it with G374/G376/G395.
3. Design backend-specific migration artifacts and a data-backfill ledger/receipt contract.
4. Implement and test a read-only inspect/plan path without granting mutation rights.
5. Implement migration execution only after exact target, namespace, role, backup and recovery gates are approved.
6. Verify a disposable isolated target and restore procedure before any production operation.
7. Extract startup mutation from the bot only when read-only readiness can prove every required object and data prerequisite.
8. Deploy runtime with a restricted identity only after active direct-SQL callers and PostgreSQL capability adapters are reconciled.
9. Keep production migration execution and bot runtime as separate release actions with separate audit records.

Failure behavior:
- unknown migration commit: stop and reconcile; never blindly replay;
- checksum/predecessor/target mismatch: stop;
- partial data backfill: use its explicit receipt and reconciliation procedure; never infer completion from process exit alone;
- readiness unavailable: bot does not start;
- missing required schema: bot reports not-ready; it does not self-heal with DDL;
- failed backup verification: no mutating migration;
- migration executor unavailable: runtime remains unchanged; do not temporarily grant DDL to the bot role.

## 10. Open owner decisions and blockers

G403 does not silently resolve the following:

1. Exact PostgreSQL provider/project/branch/database/schema and target identity remain under G397.
2. Exact migration, runtime, readiness and optional recovery role names and grants remain unselected.
3. Disposable PostgreSQL 17 target, backup/snapshot, restore and cleanup plan remain unapproved.
4. The full application schema baseline and historical migration chain are incomplete.
5. SQLite migration-history format and backup/restore execution mechanism need a separate concrete design before implementation.
6. Whether data-backfill receipts use a separate ledger table or a typed extension of an approved migration ledger requires explicit schema review.
7. Existing active direct-SQL call paths and missing PostgreSQL adapters still block a final least-privilege runtime manifest.
8. No runtime readiness checker currently proves the complete schema/security/bootstrap conjunction.

Recommended policy: retain a separate data-backfill receipt model, rather than treating every data transformation as a schema version. This is a design recommendation only and requires a separate owner decision before DDL.

## 11. Required tests before implementation acceptance

These are future test requirements; none were authored or run by G403.

- Runtime startup calls only read-only readiness and does not call either legacy initializer.
- Readiness rejects missing schema, wrong version, wrong target, wrong namespace, wrong role/security result and unavailable catalog.
- Inspect and plan do not issue INSERT/UPDATE/DELETE/CREATE/ALTER/DROP or mutate a migration ledger.
- A checksum mismatch, predecessor mismatch or already-applied key with a different checksum blocks execution.
- Two migration processes cannot apply the same migration concurrently.
- Unknown commit outcome is reconciled from ledger/structure without duplicate execution.
- Each backfill has idempotency, bounded row-count and partial-failure tests.
- SQLite legacy money migration preserves all existing validation/rejection safeguards.
- SQLite backup is verified before migration and restore behavior is tested on a disposable copy.
- PostgreSQL migration and backfill tests use an explicitly approved disposable PG17 target.
- Runtime database identity cannot create/alter/drop schema objects or mutate migration receipts.
- Runtime failure is closed and does not attempt implicit schema repair.
- No tests or fixtures copy live user financial data.

## 12. Explicit non-actions

No application code changed; no test authored or executed; no SQL/DDL, migration manifest or grant file created; no database/Neon/PostgreSQL/SQLite connection or inspection performed; no target, schema, role or credential selected; no backup/restore performed; no migration/backfill executed; no runtime configuration, Telegram polling, reminder worker or payment flag changed; no merge, PR or deployment.

**Result:** G403 defines the proposed separation between migration/bootstrap, data backfills, read-only readiness and normal bot runtime. The current bot remains unchanged. Implementation must proceed through separately approved, verifiable slices.
