# G61 — pure ProductRepository fake and contract test sources

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: fake adapter and test source added/readback-verified; tests NOT RUN.

## 1. Added files

- product_repository_contract_fakes.py — deterministic in-memory fake, final blob SHA 38887a540a486902f21b0ea8bc5b6d66a00c1857.
- tests/test_product_repository_contract.py — 11 pure contract test functions, blob SHA c7a7402e2bc6a55131ce8b40c60fde19f708a77c.
- product_repository.py — context-bound Protocol/DTO source, blob SHA 980aa77fc75ddc8d76c63763bf45ef87b4abe568.

The fake uses in-memory dictionaries and deep-copy transaction snapshots. It does not import or call SQLite/PostgreSQL adapters, storage.py, commercial_storage.py, bot.py or commercial.py.

## 2. Fake behavior

The fake supports:
- active context registration and close/replacement;
- exact user_id + generation_id owner key;
- stale context rejection;
- read/write UoW separation;
- commit only after clean exit and final context revalidation;
- rollback by discarding the working snapshot after any exception;
- deterministic failure injection after a configured write count;
- profile/progress/snapshot/plan/link/task/schedule-event operations;
- task reminder due-state simulation for atomic completion/reschedule scenarios;
- task completion CAS and schedule reschedule CAS.

This fake is a contract test double only. It is not evidence of SQLite/PostgreSQL locking, transaction or constraint semantics.

## 3. Test source inventory

Eleven test functions are now present:
1. exact owner key construction;
2. stale/closed generation rejection;
3. same user, two generation isolation;
4. injected profile write rollback;
5. plan/snapshot/link/task batch rollback;
6. task completion and reminder disable consistency;
7. reschedule failure rollback across task/reminder/event;
8. diagnostic finalization idempotency for same operation ID and fingerprint;
9. rejection of operation ID reuse with a different fingerprint;
10. full diagnostic finalization rollback after an injected mid-transaction failure;
11. rejection of operation receipt replay with a different fingerprint key version.

The finalization fake stores an in-memory operation receipt keyed by exact ProductOwnerKey + operation_id and compares both HMAC fingerprint digest and key version. It does not define or approve the production receipt table/schema. The production fingerprint provenance and keying policy remain subject to D-02 and owner review.

All tests are source-only and remain NOT RUN.

## 4. Static readback checks

GitHub readback confirmed:
- fake and test files exist on the intended integration branch;
- seven test functions are present;
- protocol and fake both use an explicit recorded_at timestamp for schedule events;
- no SQLite/PostgreSQL module imports, environment access, SQL, database connection, network call or runtime side effect exists in the pure package/fake.

No Python compilation, pytest, runtime test, GitHub Actions, database or production action was executed. This was deliberate under the current test gate.

## 5. Known limits / next hardening

- The fake does not simulate independent database connections, row locks, PostgreSQL READ COMMITTED or SQLite BEGIN IMMEDIATE.
- It does not yet model the complete diagnostic finalization operation as one public repository method.
- It does not cover plan calendar/history aggregate queries, archive/carry-forward, task reminder leases, delivery gateway or outbox.
- The fake is not imported by the application runtime.
- Before a runtime adapter is considered, contract behavior must be proven independently on both database engines after D-08 and explicit test permission.

## 6. Next step — G62

Extend the pure contract harness with a single atomic diagnostic-finalization operation and plan/task carry-forward invariants, then add source-only tests for operation idempotency, same-generation plan links and supersedes uniqueness. Do not execute tests before the permitted window.

## 7. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
