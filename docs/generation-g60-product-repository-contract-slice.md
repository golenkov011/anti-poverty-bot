# G60 — isolated ProductRepository contract slice

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: pure contract source added and readback-verified; not imported by runtime; no tests executed.

## 1. Created source artifact

Added:
- product_repository.py
- initial commit: 7bfcb9f6a4ecff070adb7ac8c85c25046cb29aa9
- validation hardening commit: 8e8bbe12913e5e1c46b21c76d2d1b4c8c1cba18e
- final blob SHA: 54ce4b776b3ddd605d820bb41d3cacb95c3119e8

The module is backend-neutral and imports only:
- standard library typing/dataclasses/time/decimal/context manager/UUID;
- existing generation_models.UserDataContext;
- existing models.UserAnswers.

It does not import storage.py, commercial_storage.py, bot.py or commercial.py.

## 2. Contents

The file defines:
- ProductRepositoryError and typed context/conflict/not-found/persistence errors;
- immutable ProductOwnerKey with from_context(UserDataContext);
- immutable DTOs for DiagnosticProgress, FinancialSnapshot, PlanRevision, PlanDiagnosticLink, ActionTask and TaskScheduleEvent;
- ProductUnitOfWork Protocol bound to one immutable UserDataContext;
- ProductRepository Protocol requiring context for every UoW.

The proposed UoW covers profile/progress, snapshots, plan revision/link, tasks, task completion/rescheduling and schedule history.

## 3. Static safety review

Readback confirmed:
- ProductRepository and ProductUnitOfWork Protocols are present;
- UserDataContext is a required argument to ProductRepository.unit_of_work;
- ProductOwnerKey includes both user_id and generation_id;
- DTOs are frozen/slot dataclasses with basic value validation;
- context-bound method docs require answers.user_id to match owner.user_id;
- the repository adapter must reject non-ACTIVE generation and mismatches in user_id, generation_id, generation_no or consent_version;
- no sqlite3/psycopg imports, environment access, SQL, database connection, network call or runtime side effect exists in this module.

No tests, compile checks, imports in application runtime or database operations were run. The file is unused by current bot runtime.

## 4. Important limitations

- DTOs are an initial contract slice; final shapes must be reconciled with product domain and approved composite keys.
- UserAnswers is the existing mutable model. Adapters must validate owner identity and avoid retaining mutable caller objects beyond the transaction.
- ProductUnitOfWork does not yet include every J1/J2 operation (plan calendar/history aggregates, archive/carry-forward, task reminder writes, retention); those require explicit contract additions before a journey can migrate.
- No concrete adapter or fake UoW is implemented.
- No existing storage API or caller has been changed.
- G34/D-07 remain approval gates for runtime integration; D-08 and explicit test permission remain gates for real adapter tests.

## 5. Next step — G61

Add a pure fake ProductUnitOfWork contract harness and deterministic tests as source only, with no runtime execution before the authorized test window. The harness must model commit/rollback, exact owner matching, stale-context rejection and injected failure after each multi-write step. Do not connect it to SQLite/PostgreSQL.

## 6. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
