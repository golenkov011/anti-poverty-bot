# G78 — function-by-function extraction и readiness API contract

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический разбор исходников и проектный контракт. Никакой код миграций/readiness не реализован и не исполнялся.

## 1. Источники

- main.py — 64856fc238d3542f00304d78e63886ea6d90741c
- storage.py — c09a051b452123071991cea517d53b124185d91b
- commercial_storage.py — b0a823cebfc5ed294a3828258175a1f857768c2e
- G77 — docs/generation-g77-startup-schema-boundary-and-per-context-migration-contract-backlog.md, blob 09bc434e86125d1e0772964176bce1fc664d5573

## 2. Current startup entrypoints — exact extraction map

### 2.1 main.py

| Current operation | Current location | Target responsibility | Required change after approval |
|---|---|---|---|
| import init_db/init_commercial_db | module imports | import-safe declarations only | imports must not connect to DB or mutate schema |
| init_db() | main() before Bot construction | S0 readiness orchestration + ordered migration runner | replace direct initializer with readiness assertion; migration runner is separate explicit operator command |
| init_commercial_db() | main() immediately after init_db | no single replacement | split into C1/P1/P2/PAY1/AI1/OPS1 migration units |
| create Bot/Dispatcher/workers | after initializers | runtime start only after readiness + restore replay | workers stay disabled until all required gates pass |

### 2.2 storage.py

| Function / operation | Existing behavior | Extraction destination | Critical conditions |
|---|---|---|---|
| _sqlite_create_user_table | CREATE TABLE for user_answers or temporary user_answers_v2 | P1 baseline schema / legacy migration artifact | explicit table allowlist; temporary table is migration-local |
| _migrate_sqlite_money_schema | catalog read; validates legacy shape; optional BEGIN IMMEDIATE rebuild; converts money; drops/replaces table | dedicated legacy product migration | require explicit migration ID, source profile, exact schema, custom/implicit index check, rollback evidence |
| _migrate_postgres_money_schema | catalog read; validates legacy columns; optional ALTER/UPDATE/TYPE/NOT NULL/DEFAULT changes | separate PostgreSQL artifact for same semantic migration | verify fractional kopecks, null policy, column constraints, transactional behavior |
| init_db PostgreSQL branch | CREATE user_answers; calls PG legacy migration | P1 schema migration, not runtime startup | no CREATE/ALTER during ordinary startup |
| init_db SQLite branch | checks sqlite_master; creates table or invokes legacy migration | P1 schema migration, not runtime startup | readiness cannot silently create missing objects |
| init_db diagnostic_progress | CREATE TABLE IF NOT EXISTS; commit | P1 schema artifact | schema version/checksum + exact backend type contract |

### 2.3 commercial_storage.py

The current init_commercial_db function is one 300+ line procedure with table/index DDL, legacy alterations, backfills and one commit. Its statements must be extracted into independent units; do not wrap the old function in a generic migration runner.

| Statement family / objects | Destination | Conditions |
|---|---|---|
| payment_intents, payment_user_locks, payments, telegram_subscription_chains, subscription_cancel_confirmations, confirmed_payment_reviews, telegram_payment_events, payment_recovery_confirmations, subscriptions | PAY1 | exact payment evidence, D-01/D-04/D-09/D-10; subscriptions remains review until entitlement projection contract approved |
| financial_snapshots, action_tasks, task_schedule_events, action_plan_revisions, plan_diagnostic_links, expense_breakdowns | P1 | generation owner keys, exact parent-child constraints; plan_diagnostic_links remains review |
| user_reminders, task_reminders | P2 | preference/occurrence split; D-06/D-03/D-10; no sends |
| ai_consents, privacy_acceptances, terms_acceptances | C1 | immutable evidence ledger and projections; no implied grant |
| ai_usage, ai_requests, ai_request_reconciliation_confirmations | AI1 | blocked until G42/G44 and D-02/D-05/D-08/D-09/D-10 |
| task_reminders INSERT…SELECT from open action_tasks | P2 backfill | remove from startup; only after generation/consent/due-time proof; no delivery |
| action_tasks.plan_id UPDATE from user_id + created_at | P1 repair/quarantine | never infer group from timestamp alone |
| subscriptions.last_payment_charge_id UPDATE from latest paid charge | PAY1 reconciliation | exact chain/charge/payload evidence; timestamp tie => review |
| 14 ALTER operations | relevant context-specific versioned artifacts | schema version/checksum and data disposition; never run inline |
| 9 CREATE INDEX operations | per-context schema artifacts | verify duplicate/null/constraint preconditions before unique indexes |

## 3. Target API — narrow contracts

The following is a design contract, not implementation code.

### 3.1 Read-only readiness

Function: check_schema_readiness(target_identity, expected_manifest) -> SchemaReadinessReport

Required input:
- target identity: backend, environment, database name/branch identity, non-secret endpoint identity;
- expected manifest version and checksum;
- migration registry expectations;
- allowed schema namespace.

Report:
- READY | MIGRATIONS_PENDING | INCOMPATIBLE | UNKNOWN;
- applied migration IDs/checksums;
- pending migration IDs;
- missing/extra/incompatible objects;
- restore/deletion replay status;
- worker startup eligibility;
- safe diagnostic codes without raw rows, secrets or financial values.

Invariant: read-only. Must not create tables, alter columns, backfill, write receipts, initialize workers or infer a target from ambient production env.

### 3.2 Explicit migration execution

Function: apply_migrations(target_identity, migration_ids, authorization, execution_limits) -> MigrationRunReport

Required input:
- exact target identity;
- exact allowlisted migration IDs;
- owner/operator authorization bound to target + IDs;
- approved source revision and checksums;
- batch/time limits;
- recovery policy.

Invariant:
- never called from import or ordinary application startup;
- refuses production unless separately authorized for exact operation;
- refuses unknown checksum/dependency or stale source revision;
- records durable PREPARED/RUNNING/COMPLETED/NEEDS_REVIEW receipt;
- no Telegram/AI/payment provider calls;
- no silent retry for uncertain non-idempotent step.

### 3.3 Startup gate

Function: assert_runtime_ready(report, required_contexts, restore_replay_report) -> RuntimeReadinessToken

Token is short-lived and bound to target identity, schema manifest/checksum, applied migration set, restore replay generation/epoch, readiness timestamp and process instance.

Runtime startup must fail closed if token is absent, stale, target-mismatched, or any required context is not ready. Workers receive the same startup epoch and cannot start independently before the gate.

## 4. Import-side-effect-free contract

For application modules and all transitive imports:

Allowed at import:
- constants, immutable type declarations, dataclasses, protocols;
- function/class definitions;
- router and handler registration declarations that do not access DB/network;
- pure configuration parsing only if it does not read secrets into logs or open connections.

Forbidden at import:
- get_db()/psycopg/sqlite connection;
- DDL/DML, schema inspection, data backfill;
- Telegram Bot/session construction or network requests;
- AI provider client network initialization;
- worker task creation, scheduling or polling;
- secret printing/logging;
- environment-dependent database creation.

Required future evidence:
1. isolated import test with DB connection factory patched to raise;
2. network client constructors patched to raise;
3. import all application modules and assert no calls occurred;
4. compare DB catalog before/after import in a disposable DB only after authorization;
5. assert no asyncio tasks/workers were created;
6. run both SQLite and PostgreSQL import/readiness checks without exposing secrets.

Until the approved test window, this remains a required acceptance test, not executed evidence.

## 5. Migration receipt and recovery model

Each migration receipt should contain migration_id, semantic_version, backend_artifact_checksum, source_revision, expected_manifest_checksum, target_identity fingerprint (non-secret), status/phase, timestamps, bounded checkpoint cursor, aggregate counts, postcondition digest, operator authorization reference, and recovery action/reason when NEEDS_REVIEW.

Never store BOT_TOKEN, DATABASE_URL, API keys, passwords, financial payloads, prompt/answer text, full user profile, payment credentials or unnecessary Telegram personal data.

Recovery:
- PREPARED with no side effect may be safely abandoned;
- RUNNING with proven transactional rollback may resume according to unit policy;
- uncertain external/non-idempotent side effect becomes UNKNOWN/NEEDS_REVIEW;
- no automatic replay of ambiguous data mappings;
- migration completion requires postcondition proof, not merely a successful SQL return.

## 6. Proposed extraction tickets and completion criteria

| Ticket | Work package | Output artifact | Acceptance evidence |
|---|---|---|---|
| G78-A | inventory and freeze current DDL source | statement-to-unit manifest | every CREATE/ALTER/INDEX/backfill mapped exactly once |
| G78-B | split storage.py base schema and money migration | SQLite/PG migration artifacts | no DDL in init_db runtime path; legacy migration separately invokable |
| G78-C | split commercial initializer by ownership | C1/P1/P2/PAY1/AI1/OPS1 artifacts | no cross-context initializer transaction |
| G78-D | schema registry/readiness checker | S0 registry + read-only checker | repeated readiness checks are side-effect free |
| G78-E | explicit migration CLI/operator entrypoint | allowlisted runner | exact target+IDs+authorization required |
| G78-F | runtime startup gate | startup token and worker gate | no worker starts on pending/incompatible schema or incomplete restore replay |
| G78-G | import side-effect guard | tests and static import policy | no DB/network/worker side effects at import |
| G78-H | failure/restore rehearsal | recovery evidence bundle | crash points and uncertain steps reconciled without blind replay |

No ticket is authorized for implementation yet. This backlog only defines work and acceptance.

## 7. Blocking owner decisions

- G34 lifecycle state machine and procedure registry: OPEN.
- D-01 through D-10: OPEN.
- S0 baseline and migration registry policy: not approved.
- D-02 key custody and fingerprint key version: not approved.
- D-07/D-08 product ownership and key constraints: not approved.
- D-06 reminder unknown-send semantics: not approved.
- D-04/D-09 payment entitlement/evidence: not approved.
- D-05 AI provider/request policy: not approved.
- D-10 retention/access: not approved.

## 8. Execution status

- Static source review only.
- No code changes to application modules.
- No database connections/catalog/data reads.
- No DDL/DML/migrations.
- No tests/compile/GitHub Actions.
- No production, Neon, Infrlo, Telegram, payment provider, AI provider, deployment, secret or PR workflow changes.
- Old Infrlo SQLite data remains out of scope.
- Release remains NO-GO pending approvals, implementation, authorized isolated evidence, tests and explicit owner Go.
