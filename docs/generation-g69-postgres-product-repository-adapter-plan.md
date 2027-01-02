# G69 — PostgreSQL ProductRepository adapter implementation plan and SQLite parity contract

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: implementation plan only. No PostgreSQL connection, adapter, migration or test executed.

## 1. Entry gates

Same gates as G68:
- G34 approved;
- D-07 generation mapping/key design approved;
- D-08 exact isolated test database/branch and permission approved;
- final composite keys/FKs/unique constraints approved;
- schema registry/readiness contract accepted;
- owner explicitly authorizes implementation.

Neon production branch remains untouched. The test branch is not connected or queried by this task.

## 2. Planned module boundary

Proposed new module: product_repository_postgres.py.

Allowed dependencies:
- stdlib typing/contextlib/datetime/uuid;
- psycopg adapter only after dependency/driver approval;
- pure product_repository.py DTOs/Protocols;
- generation_models.UserDataContext;
- injected direct connection factory/pool and lifecycle validator.

Forbidden:
- default DSN or environment lookup;
- importing production storage.get_db/commercial_storage.get_db;
- connecting to Neon production;
- automatic DDL/migration/backfill;
- provider/Telegram/network calls inside transaction;
- nested repository connections;
- logging connection strings, user identifiers or financial payloads.

## 3. Transaction and lock order

Planned write UoW:
1. Acquire DB connection from explicitly injected factory.
2. Begin transaction at approved isolation level (G3 specifies READ COMMITTED).
3. Acquire per-user generation mutex row in generation_user_locks using exact user_id.
4. Lock exact generation row and validate generation_id, generation_no, state ACTIVE and consent_version.
5. Establish immutable ProductOwnerKey and validate all subsequent product operations against it.
6. Apply product row locks/CAS in the approved order.
7. Perform no external network calls in transaction.
8. Revalidate exact generation fence before commit.
9. Commit once; on any exception rollback and release connection.

Lock ordering must be deterministic and consistent with G3/G41:
- user lifecycle mutex;
- generation row;
- consent evidence/projection as approved;
- product parent rows;
- product child rows;
- operation receipt row where used.

No adapter may acquire a lower-order lock and later request the lifecycle mutex.

## 4. Query and type contract

- All PRODUCT predicates and joins include user_id + generation_id.
- Local IDs (snapshot_id, plan_id, task_id, event_id) are combined with owner columns.
- Every UPSERT conflict target matches final composite PK/unique constraint.
- PostgreSQL BIGINT values remain integers; monetary values are integer kopecks.
- Decimal ratio/reserve values are serialized as canonical decimal text or approved numeric type consistently with SQLite.
- UTC timestamps are timezone-aware at API boundaries and stored using one approved representation.
- No PostgreSQL-only shortcut may weaken the logical SQLite contract.

## 5. Concurrency/CAS contract

- Generation mutex serializes revoke/delete/finalization and product writes.
- Task completion uses expected status and exact composite owner.
- Reschedule uses expected due_at/row_version and exact task key.
- Reminder/schedule updates share one transaction with task state.
- Unique supersedes and previous-plan constraints are generation-scoped.
- Receipt lookup is locked/unique by (user_id,generation_id,operation_id).
- A lost commit acknowledgement is reconciled by exact receipt lookup, never blind retry.

Exact rowcount is required for every state transition. A zero-row CAS result is a conflict/no-op according to the method contract, not an implicit success.

## 6. SQLite/PostgreSQL parity matrix

| Concern | SQLite adapter (G68) | PostgreSQL adapter (G69) | Required logical equivalence |
|---|---|---|---|
| Context owner | UserDataContext + generation mutex | UserDataContext + row mutex | Same exact user/generation/consent version |
| Write serialization | BEGIN IMMEDIATE before lifecycle read | READ COMMITTED + SELECT FOR UPDATE mutex/generation | No stale write after close |
| Read UoW | Query-only/read-only connection mode | Read-only transaction/role where available | No mutation |
| Commit/rollback | Single connection transaction | Single DB transaction | All-or-nothing |
| CAS | UPDATE predicate + rowcount | UPDATE predicate + rowcount | Same success/conflict result |
| Unique key | SQLite PK/unique/partial indexes | PostgreSQL PK/unique/partial indexes | Same logical uniqueness |
| FK behavior | PRAGMA foreign_keys ON, explicit verification | FK constraints and actions | Same ownership integrity |
| Nullability | Explicit NOT NULL; no SQLite legacy PK loophole | PK/NOT NULL | Same effective NOT NULL |
| Money | Integer kopecks within range | BIGINT kopecks within range | Exact minor-unit values |
| Decimal metrics | Canonical decimal text or approved type | Same logical precision | No rounding drift |
| Timestamps | UTC ISO or approved integer epoch | timestamptz/approved storage | Same UTC instants |
| Partial indexes | Exact predicate in SQLite catalog | Exact predicate in PostgreSQL catalog | Same filter semantics |
| Lock errors | SQLITE_BUSY/LOCKED classification | serialization/deadlock/lock timeout classification | Safe bounded retry policy |
| Unknown commit | Exact operation receipt lookup | Exact operation receipt lookup | No duplicate finalization |

## 7. Required PostgreSQL test evidence (not run)

- two independent connections race on same user/generation mutex;
- close/revoke races with product write;
- task completion and reschedule CAS;
- transaction rollback after every finalization write;
- exact rowcount and constraint error mapping;
- receipt unique conflict and lost commit acknowledgement;
- payment rows remain outside generation scope;
- SQLite/PostgreSQL contract vectors return identical logical results;
- no connection pool checkout to production branch;
- test role cannot access production branch;
- no secrets in logs;
- read-only readiness and no automatic schema repair.

## 8. Combined adapter rollout order

1. Pure contract/fake reviewed.
2. SQLite adapter implemented and passes isolated suite.
3. PostgreSQL adapter implemented and passes isolated suite.
4. Cross-backend contract suite proves parity.
5. Migration registry/readiness and schema manifests reconcile both engines.
6. Full product journeys J1–J5 pass.
7. AI/payment/consent boundaries and deletion replay pass.
8. Legal/operational/payment release gates and owner Go/No-Go.

Do not deploy one backend adapter while the other backend remains semantically different if both are part of the supported product contract.

## 9. Next step — G70

Prepare the unified adapter release gate and isolated environment proof checklist. Do not connect to either database or implement adapters before approval.

## 10. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
