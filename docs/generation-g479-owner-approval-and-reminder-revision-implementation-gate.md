# G479 — Owner approval receipt and reminder revision implementation gate

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Approval baseline: G477 at b80f8d9c8f3859ad104562d466539843e26ad386
Current source baseline: ff0f099974cb3091fb83186c2cbc4940dd098c90

## 1. Owner approval

Owner response received: “Утверждаю, продолжай по плану.”

Interpretation: the owner approves all five decisions in G477, O477-01 through O477-05, as written and without amendments.

### O477-01 — three source revisions

Approved:
- user_reminders.schedule_revision;
- task_reminders.schedule_revision;
- action_tasks.task_revision.

Only effective persisted changes increment the relevant counter, in the same transaction. A multi-field user-settings update increments once. No-op updates do not increment. No fourth counter, generic version framework, revision-history table or trigger-maintained counter is introduced.

### O477-02 — baseline

Approved baseline revision 1 for existing and newly inserted rows. Revision 1 is a new concurrency epoch, not a reconstruction of historical changes. A default of 1 preserves compatibility with existing INSERT statements that omit the new column. Application writers own later increments.

### O477-03 — writer ownership

Approved coverage of all active writers:
- USER_DATA reminder settings and interval recalculation;
- USER_DATA paid-follow-up and shared adaptive scheduler;
- USER_DATA diagnostic finalization;
- PAYMENT/FINALIZE premium plan settlement;
- confirmed reminder delivery finalization through ExternalOperation.

Legacy direct helpers require compatibility review before retirement. Active worker calls to advance_reminder() and advance_task_reminder() remain until the replacement occurrence/ExternalOperation flow is implemented atomically.

### O477-04 — migration and startup boundary

Approved:
- additive, versioned migration artifact;
- use of the already approved migration identity/checksum model;
- no reminder-revision DDL or backfill as a normal-startup side effect;
- read-only startup schema/readiness verification;
- fail-closed behavior when the required revision contract is absent;
- explicit migration coverage for task_reminders.

### O477-05 — staged backend boundary

Approved:
- implement and test the currently supported reminder backend first;
- no PostgreSQL reminder parity claim until a concrete adapter, migration path and integration tests exist;
- no live database changes or production backend switch under this work package;
- preserve behavioral parity when PostgreSQL support is later implemented.

## 2. Approval boundary

This approval authorizes source-controlled implementation and test authoring for the O477 logical contract on the integration branch, in reviewable slices.

It does not authorize:
- connecting to, inspecting or changing any live SQLite/PostgreSQL/Neon/Infrlo/production database;
- executing or applying any migration, including on production;
- changing production storage/backend configuration;
- Telegram or payment-provider calls;
- deployment, restart, merge or PR operations;
- claiming tests passed unless they were actually executed and their results inspected.

Any exact-target migration execution remains a separate approval gate. The approved migration artifact must be immutable and checksum-pinned before any future execution request.

## 3. Source baseline findings that constrain the first slice

The current branch source was rechecked at ff0f099974cb3091fb83186c2cbc4940dd098c90.

1. main.py calls init_db() and init_commercial_db() during ordinary startup before creating the Telegram Bot session.
2. storage.py::init_db() and commercial_storage.py::init_commercial_db() are schema initializers, not read-only readiness checks. The commercial initializer creates tables/indexes, performs compatibility-column changes and data backfills.
3. Neither storage.py nor commercial_storage.py contains a schema_migrations implementation or a read-only revision readiness check.
4. The current SQLite startup path has no operational migration runner or SQLite migration manifest. G309 also records that no dedicated database migration runner/ledger was found in the reviewed runtime source.
5. The existing PostgreSQL migration ledger and manifests are PostgreSQL-specific, marked design-only/not authorized for execution, and do not establish an applied SQLite schema version.
6. migrations/sqlite_external_operation_schema_v1.sql contains a SQLite schema_migrations table as part of a proposed 0→1 artifact, but its checksum note leaves migration_key unassigned. The artifact is not evidence that the ledger exists in any actual database.
7. The actual SQLite target schema and applied migration history remain unknown. No offline database copy is available.

Consequently, do not invent a current SQLite schema_version or assume that the proposed SQLite 0→1 artifact was applied. A new revision migration cannot safely claim a predecessor until the SQLite baseline/bootstrap chain is made explicit in source and its readiness contract is testable.

## 4. Implementation sequence

Proceed in thin, reviewable slices:

1. **Migration/readiness baseline:** define the source-controlled SQLite baseline and migration identity chain without connecting to a database. Resolve the interaction between the approved O310 key format and later PostgreSQL-specific G374/G395 keys; do not silently rewrite existing immutable artifacts.
2. **Revision migration artifact:** author one additive SQLite migration that adds all three revision columns with baseline/default 1, plus an exact-byte SHA-256 manifest entry under the approved identity rules. Include structural tests for existing/new rows and compatibility with legacy INSERT statements.
3. **Read-only readiness:** add a typed check for all three columns and supported migration receipt/version. It must not create, alter, backfill, insert ledger rows or repair schema.
4. **Startup boundary:** separate schema-changing initializers/backfills from normal runtime startup; normal startup must call read-only readiness and fail closed. Keep any manually invoked migration/bootstrap path separate and disabled by default.
5. **Writer updates:** implement revision increments in every approved writer transaction, with tests for effective change, no-op, multi-field update, plan replacement and cross-capability ownership.
6. **Occurrence/ExternalOperation integration:** capture and compare source revisions at materialization, final authorization and finalization; do not introduce a second delivery state machine.
7. **Atomic worker replacement:** replace active legacy worker advancement only when the complete occurrence/ExternalOperation path is implemented and tested end-to-end.
8. **PostgreSQL remains blocked:** no parity claim until a real PostgreSQL reminder/task adapter and its isolated integration tests exist.

## 5. Verification constraints

The repository is Python-based and its test suite uses pytest. TDD remains mandatory: add focused failing tests before implementation, then run focused and full tests when an execution environment is available.

At this point, no tests were run in this approval-record step. The previously noted GitHub Actions quota constraint must be rechecked after its expected reset; it is not evidence that the quota has reset. Do not claim RED/GREEN or passing status without actual test output.

## 6. Non-actions

This record changes no application code, tests, SQL, schema, database, startup behavior, runtime configuration or deployment. No test, build, GitHub Actions workflow, Telegram request or provider request was executed.
