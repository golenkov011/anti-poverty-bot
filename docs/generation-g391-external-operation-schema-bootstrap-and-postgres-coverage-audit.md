# G391 — ExternalOperation schema bootstrap and PostgreSQL coverage gap

Дата: 2026-12-28  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `e758f83e7b67527cea6c73cedeb8864b8c3566fa` (G390)  
Тип работы: read-only schema/bootstrap audit; без изменения runtime-кода, SQL, схемы или БД.

## 1. Executive finding

G391 обнаружил отдельный schema bootstrap gap, который нельзя закрыть одной миграцией Authorization Fence:

- SQLite schema artifact `migrations/sqlite_external_operation_schema_v1.sql` содержит 6 таблиц, 10 индексов и 4 immutable triggers для `schema_migrations`, ExternalOperation и Authorization Fence.
- Artifact header прямо говорит, что runner, transaction wrapper, backup, lock и recovery protocol в файле отсутствуют. Migration key не назначен.
- `main.py` startup вызывает только `init_db()` и `init_commercial_db()`; ни один из этих вызовов не применяет SQLite artifact.
- `SQLiteExternalOperationReadinessCapability` умеет проверять наличие этих объектов, но это read-only проверка. В `main.py` она не вызывается.
- PostgreSQL source artifacts G374/G376 покрывают только `user_authorization_fences` и `schema_migrations`. PostgreSQL DDL для четырёх ExternalOperation tables не найдено.

**Итог:** текущие schema artifacts не доказывают, что ExternalOperation schema установлена в каком-либо runtime database. Для PostgreSQL payment stack schema coverage неполная. Реальное состояние SQLite/Infrlo/Neon не проверялось, поэтому нельзя утверждать, что deployed DB отсутствует schema; это требует отдельной разрешённой проверки.

## 2. SQLite ExternalOperation schema artifact

Artifact:
- File: `migrations/sqlite_external_operation_schema_v1.sql`
- Blob SHA: `595e2cf9d5819cd241e8cb9de8fdf0a53b279624`
- SHA-256 from sidecar: `611ecd2774083065c4eacace61c2417867bfc85e733bf009a573320bfabf5835`
- Proposed schema transition: `0 -> 1`
- Migration key: **not assigned**
- Byte contract: exact UTF-8 bytes, no BOM, LF only; no runtime normalization.
- Sidecar explicitly says digest is not a migration receipt and does not prove execution/application/atomicity.

### 2.1. Six tables

| Table | Role |
|---|---|
| `schema_migrations` | immutable migration receipt/version ledger |
| `external_operations` | external side-effect operation state and lease |
| `external_operation_identity_aliases` | HMAC identity aliases |
| `external_operation_audit_events` | append-only operation audit |
| `external_operation_notifications` | notification delivery state |
| `user_authorization_fences` | same-user authorization and dispatch fence |

### 2.2. Ten indexes

1. `idx_external_operations_status_lease_expires_at_updated_at_operation_id`
2. `idx_external_operations_status_updated_at_operation_id`
3. `idx_external_operations_domain_status_updated_at_operation_id`
4. `idx_external_operations_user_id_domain_created_at`
5. `idx_external_operations_workflow_id_where_workflow_id_not_null`
6. `idx_external_operations_generation_id_domain_status_where_generation_id_not_null`
7. `idx_external_operation_identity_aliases_operation_id`
8. `idx_external_operation_audit_events_operation_id_created_at_event_id`
9. `idx_external_operation_audit_events_created_at_event_id`
10. `idx_external_operation_notifications_delivered_at_delivery_unknown_created_at`

### 2.3. Four immutable triggers

- `trg_schema_migrations_immutable_before_update`;
- `trg_schema_migrations_immutable_before_delete`;
- `trg_external_operation_audit_events_immutable_before_update`;
- `trg_external_operation_audit_events_immutable_before_delete`.

The artifact also requires foreign-key enforcement to be enabled and verified by the future connection/session boundary. It contains no data backfill or legacy-table access.

## 3. Runtime readiness contract vs actual startup

`sqlite_payment_capabilities.py` defines:
- `_REQUIRED_TABLES`: all six tables above;
- `_REQUIRED_COLUMNS`: expected columns for each table;
- `_REQUIRED_INDEXES`: all ten indexes;
- `_REQUIRED_TRIGGERS`: all four triggers.

`SQLiteExternalOperationReadinessCapability.get_external_operation_readiness()`:
- requires an active READ ONLY/query-only transaction;
- reads SQLite catalog metadata;
- checks required tables, columns, indexes and triggers;
- reads latest `schema_version` from `schema_migrations`;
- returns NOT_READY / MIGRATION_REQUIRED / UNKNOWN according to the observed state.

This is not a migration runner. It does not create schema, insert a migration receipt, apply DDL or recover an unknown migration outcome.

### 3.1. Startup source check

`main.py` calls:
- `storage.init_db()`;
- `commercial_storage.init_commercial_db()`.

The inspected startup sequence does not:
- read `migrations/sqlite_external_operation_schema_v1.sql`;
- execute its DDL;
- insert its migration receipt;
- call `readiness_unit_of_work()`;
- call `get_external_operation_readiness()`.

`sqlite_transaction_session.py` owns transaction/session lifecycle only and does not migrate schema. `sqlite_payment_capabilities.py` readiness is read-only. The artifact header confirms there is no runner in the SQL file.

Therefore there is no source-evidenced automatic bootstrap path for the six-table ExternalOperation schema in normal startup.

This is a code-path finding only. It does not prove the currently deployed SQLite database lacks the schema; the artifact may have been applied out-of-band, but no such application receipt or live DB evidence was inspected in this task.

## 4. PostgreSQL schema coverage

Current PostgreSQL artifacts:
- G374: `migrations/postgres_user_authorization_fence_v1.sql` creates `user_authorization_fences`;
- G376: `migrations/postgres_schema_migrations_ledger_v1.sql` creates `schema_migrations`;
- G376 manifest pins the exact G374 migration key/version/checksum.

No PostgreSQL DDL artifact was found for:
- `external_operations`;
- `external_operation_identity_aliases`;
- `external_operation_audit_events`;
- `external_operation_notifications`.

The SQLite artifact cannot be applied as PostgreSQL SQL:
- SQLite trigger syntax and `RAISE(ABORT,...)` are dialect-specific;
- SQLite CHECK/type expressions such as `typeof()` require PostgreSQL-native redesign;
- column types, indexes, trigger functions, transaction semantics and exact fingerprint must be mapped explicitly.

### 4.1. Coverage matrix

| Object family | SQLite artifact | PostgreSQL artifact | Current coverage |
|---|---|---|---|
| Authorization Fence | yes | G374 | PostgreSQL source artifact exists; not applied/verified |
| Migration ledger | yes | G376 | PostgreSQL source artifact exists; not applied/verified |
| ExternalOperation main table | yes | no | Missing PostgreSQL DDL |
| Identity aliases | yes | no | Missing PostgreSQL DDL |
| Immutable audit events | yes | no | Missing PostgreSQL DDL |
| Operation notifications | yes | no | Missing PostgreSQL DDL |
| ExternalOperation indexes | 10 | no complete PG set | Missing PostgreSQL DDL |
| Immutable triggers | 4 SQLite triggers | no corresponding PG functions/triggers | Missing PostgreSQL design |

The G377-R2 golden fingerprint inventory intentionally pins exactly two PostgreSQL tables (Authorization Fence and schema ledger). It does not include ExternalOperation objects. That two-table fingerprint cannot be reused as proof of the complete payment runtime schema.

## 5. Consequences for PostgreSQL payment adapters

The SQLite capability builder requires these tables and constructs:
- payment scope lock and ExternalOperation repository;
- operation identity alias lookup/registration;
- audit event append;
- lease/claim/state transitions;
- readiness query.

G373 session/factory does not create these objects. G374/G376 DDL do not create the four missing ExternalOperation tables. Thus a PostgreSQL payment manager cannot be considered complete after only integrating G373 + G374 + G376.

Before any payment adapter implementation:
1. design PostgreSQL DDL for the four missing tables;
2. define exact PK/unique/check/FK/ownership invariants;
3. define immutable audit enforcement with PostgreSQL-native trigger functions;
4. map all ten indexes to actual query patterns;
5. extend migration manifest and fingerprint inventory to include all required objects;
6. define exact migration key/version/checksum and predecessor relationship;
7. get separate owner approval for the source artifact and later execution target.

No DDL is authored in G391.

## 6. Required migration runner behavior

The future runner must:
- verify exact raw artifact bytes against approved manifest checksum;
- check exact target identity, schema namespace and expected predecessor version;
- acquire transaction-scoped migration lock;
- execute DDL and immutable receipt in one transaction where supported;
- handle unknown commit outcome by read-only reconciliation, never blind replay;
- verify all expected tables/columns/constraints/indexes/triggers and structural fingerprint;
- preserve immutable receipts/audit events;
- fail closed on partial/mismatched schema;
- produce safe evidence without logging credentials or personal data;
- use a dedicated migration executor credential, not bot runtime.

The runner must support distinct schema contexts: the initial two-table G374/G376 PG context is not automatically equivalent to the full ExternalOperation/payment schema context.

## 7. Approval and execution boundaries

Already approved:
- G373 source-only PostgreSQL session/factory + fake-driver tests;
- G374 source-only PostgreSQL Authorization Fence DDL/static tests;
- G376 source-only PostgreSQL ledger DDL + G374 manifest;
- PostgreSQL 17 major version selection (G377-R3).

Not approved:
- SQLite migration runner implementation/execution;
- PostgreSQL ExternalOperation DDL authoring;
- target database/schema/role selection;
- Neon catalog inspection or connection;
- migration runner implementation;
- applying any migration or seeding fence rows;
- payment/user-data PostgreSQL adapters;
- runtime switch, production grants, payment enablement, merge, PR or deployment.

The SQLite artifact checksum sidecar is not evidence that the SQLite artifact was applied. G374/G376 approvals do not authorize a new PostgreSQL ExternalOperation schema artifact.

## 8. Next safe step

G392 should be a design-only PostgreSQL ExternalOperation schema mapping packet:
- map each SQLite table/column/constraint/index/trigger to PostgreSQL types and semantics;
- preserve identity alias uniqueness, workflow lookup and operation CAS semantics;
- define audit immutability without SQLite trigger syntax;
- reconcile the new object inventory with G377 fingerprint contracts and G376 ledger versioning;
- identify any additive schema changes separately from the already approved G374/G376 artifacts.

Only after the design is complete should a separate owner approval be requested for source-only PostgreSQL ExternalOperation DDL and structural tests. Target execution remains a separate approval.

## 9. Verification / non-actions

- Inspected SQLite migration artifact and SHA-256 sidecar.
- Inspected `sqlite_payment_capabilities.py`, `sqlite_transaction_session.py`, `transaction_manager.py`, `main.py` and startup tests.
- Inspected PostgreSQL migration artifacts and the G377 two-object fingerprint boundary.
- No live SQLite/PostgreSQL/Neon DB was inspected.
- No migration runner, schema DDL, test, database, seed or role was changed.
- No tests or GitHub Actions were run.
- No runtime switch, merge, PR or deployment occurred.

## 10. Verdict

ExternalOperation schema bootstrap is not part of the ordinary startup initializer in source. The SQLite schema artifact exists but has no evidenced runner/application receipt. PostgreSQL has DDL only for the Authorization Fence and schema ledger; four ExternalOperation tables and their indexes/immutability constraints remain unmapped and absent from PostgreSQL migration artifacts.

**Payment PostgreSQL runtime remains NOT READY / FAIL CLOSED.**
