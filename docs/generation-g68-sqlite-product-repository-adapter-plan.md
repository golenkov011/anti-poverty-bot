# G68 — SQLite ProductRepository adapter implementation plan (approval-gated)

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: implementation plan only. No adapter source, SQLite connection or migration created.

## 1. Entry gates

Do not start concrete adapter code until all are true:
- G34 lifecycle aggregate/state machine/procedure registry approved;
- D-07 generation identity and legacy mapping/quarantine rules approved;
- D-08 exact isolated test DB identity/permission and runtime test window approved;
- final product composite key shapes approved;
- G46 schema readiness/registry design accepted;
- owner authorizes the adapter implementation slice.

Broad "continue" does not override these explicit gates.

## 2. Planned module boundary

Proposed new module: product_repository_sqlite.py.

Allowed dependencies:
- stdlib sqlite3/contextlib/datetime;
- pure product_repository.py DTOs/Protocols;
- generation_models.UserDataContext;
- an explicitly injected connection factory;
- injected lifecycle context validator/fence interface.

Forbidden:
- importing bot.py/commercial.py;
- importing production storage.get_db or commercial_storage.get_db;
- default DB file path;
- reading DATABASE_URL/DB_PATH/environment;
- creating directories or DB files;
- calling init_db/init_commercial_db;
- schema DDL, auto-migration or backfill;
- Telegram/provider/network calls;
- nested independent UoWs or implicit commit.

## 3. Connection and transaction contract

1. Adapter receives connection_factory as constructor dependency; no default.
2. Connection must target an already-existing DB; URI mode=rw/no-create behavior required for file-backed SQLite.
3. Before any product read/write, acquire the approved lifecycle mutex/fence and validate UserDataContext.
4. Write UoW begins with BEGIN IMMEDIATE before generation/context state is read, following G2 lock-order requirements.
5. One connection belongs to one UoW; no repository method opens another connection.
6. Read UoW must be read-only and reject mutation methods.
7. Clean write-UoW exit commits once; any exception rolls back; close connection in finally.
8. Final context/fence check occurs before commit.
9. Busy/locked errors are classified; no unbounded retry inside the repository.
10. No external operation or Telegram send occurs while the DB transaction is open.

The exact lifecycle lock acquisition and SQLite connection mode must be reconciled with G34/G2 before implementation.

## 4. Query contract

Every PRODUCT query uses the exact owner key from ProductOwnerKey:
- user_id;
- generation_id;
- generation_no/state validation in lifecycle record, not inferred from product row.

Local identifiers are always combined with owner:
- (user_id,generation_id,snapshot_id);
- (user_id,generation_id,plan_id);
- (user_id,generation_id,task_id);
- (user_id,generation_id,event_id).

All JOIN, UPDATE, DELETE and UPSERT predicates include the same generation scope. Conflict targets must match the final approved composite PK/unique constraints.

SQL values use bound parameters. SQL identifiers come only from static allow-listed manifest names. No dynamic untrusted table/column names.

## 5. Error and rowcount mapping

- stale/closed generation → ProductContextMismatch;
- exact owner key not found → ProductRecordNotFound or safe False where contract defines CAS miss;
- expected status/due_at/version mismatch → ProductWriteConflict;
- uniqueness/check/foreign-key violation → typed conflict after rollback;
- disk/connection/locked/IO failure → ProductPersistenceUnavailable with safe error code;
- unexpected schema/version → fail closed; do not invoke migration.

A mutation must inspect exact rowcount. Zero rows is not silently treated as success unless the method explicitly defines an idempotent no-op for the same operation receipt.

## 6. Schema/readiness integration

Adapter must refuse to operate if:
- registry missing/unknown;
- physical schema drift exists;
- a migration is partial;
- required generation tables/constraints are absent;
- mixed ownership/quarantined table is accessed by an unapproved path.

Readiness checker remains read-only. Adapter does not repair or create schema.

## 7. Implementation phases after approval

1. Connection factory and read/write UoW lifecycle.
2. Context validator/fence integration.
3. Core profile/progress/snapshot CRUD with composite owner predicates.
4. Plan/task methods and CAS/joins.
5. Atomic diagnostic finalization and receipt lookup.
6. Typed error mapping and exact rowcount checks.
7. Read-only schema readiness gate.
8. Isolated SQLite contract tests and injected-failure tests.
9. Only after SQLite passes, implement PostgreSQL adapter with equivalent logical contract.
10. No production switch until full regression and owner Go/No-Go.

## 8. Required SQLite test evidence (not run)

- missing DB path does not create a file;
- write UoW uses BEGIN IMMEDIATE before context read;
- read UoW rejects writes;
- clean commit and exception rollback;
- stale context rejected before reads/writes and before commit;
- exact composite ownership blocks cross-generation access;
- duplicate/unique conflict maps correctly;
- CAS rowcount behavior;
- finalization receipt and result commit atomically;
- crash/partial migration readiness fails closed;
- no hidden call to existing production init functions;
- no environment or default path access;
- all tests use isolated disposable paths only.

## 9. Next step — G69

Prepare the matching PostgreSQL adapter plan and parity table. Keep implementation blocked until the same owner gates and isolated test permission are satisfied.

## 10. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
