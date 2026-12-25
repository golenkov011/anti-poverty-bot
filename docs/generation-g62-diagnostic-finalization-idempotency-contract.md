# G62 — atomic diagnostic finalization contract and idempotency gap

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: pure contract/fake/test sources added and readback-verified; no tests executed and no runtime integration.

## 1. New contract elements

Updated product_repository.py with:
- DiagnosticFinalizationCommand;
- DiagnosticFinalizationResult;
- ProductUnitOfWork.finalize_diagnostic(command).

Command requires:
- stable operation_id UUID;
- 64-character lowercase HMAC-SHA-256 fingerprint digest plus fingerprint key version;
- exact expected diagnostic progress at the stability step;
- completed UserAnswers;
- snapshot, plan revision, plan-to-snapshot link and task batch with matching local IDs.

Result returns exact operation_id, snapshot_id, plan_id, task_ids and whether the operation was already committed.

The contract requires:
- same owner + operation_id + same fingerprint → return prior result;
- same owner + operation_id + different fingerprint → conflict;
- operation receipt and all product writes commit atomically;
- failure at any write boundary rolls back profile, snapshot, plan, tasks, reminders, link and progress deletion.

## 2. Fake implementation

Updated product_repository_contract_fakes.py:
- in-memory operation_receipts keyed by ProductOwnerKey + operation_id;
- exact fingerprint conflict detection;
- progress-state check;
- previous task archival and reminder invalidation;
- profile/snapshot/plan/task/reminder/link/progress operations in one working transaction;
- operation receipt persisted last;
- commit only after final active-context revalidation.

The fake is not a production schema or adapter. It does not decide the durable physical receipt table.

## 3. Test source inventory

tests/test_product_repository_contract.py now contains 11 test functions. Three new cases cover:
- idempotent retry with the same operation ID/fingerprint;
- conflict when an operation ID is reused with a different fingerprint;
- injected failure during finalization rolls back all writes and preserves progress.

The seven earlier owner/context/rollback/task/schedule cases remain.

All tests remain NOT RUN.

## 4. Critical finding in current runtime

The current commercial_storage.finalize_diagnostic implementation has no explicit operation_id or durable operation receipt. When progress is absent, it heuristically checks whether the profile matches and whether a recent snapshot has the same income, balance and risk level, then returns False.

That heuristic is useful as a legacy duplicate guard, but it is not a strong generation-scoped idempotency proof:
- same profile values can recur in a distinct diagnostic run;
- no exact run identity is stored with snapshot/plan/task writes;
- retry cannot prove that the exact original plan/task batch was committed;
- the result is not bound to a generation identity.

Do not remove the legacy guard until a new durable idempotency contract is implemented and verified.

## 5. Production receipt/fingerprint decision still open

The fake uses an in-memory receipt only. Production requires a durable design decision:
- stable diagnostic_run_id/operation_id must be created before finalization and survive retry/restart;
- exact operation receipt must be committed atomically with product writes;
- receipt must point to exact snapshot/plan/task result IDs;
- retention and deletion behavior must be defined;
- operation identity must be scoped by user_id + generation_id;
- raw financial answers and plan text must not be copied into generic operation journals.

A plain unkeyed hash of low-entropy financial answers is not an adequate privacy boundary. Fingerprint provenance, integrity key custody and recovery depend on D-02. A durable receipt table or approved equivalent requires owner/architecture approval and schema manifest update. No such table has been created.

## 6. Readback checks

Readback confirmed:
- command/result DTOs and protocol method exist;
- fake stores operation receipts and enforces fingerprint conflict;
- 10 test functions are present;
- no SQLite/PostgreSQL imports, SQL, environment access, DB connection, network call or runtime integration was introduced.

No Python compilation, pytest, runtime test, Actions, database or production operation was run.

## 7. Next step — G63

Prepare the durable diagnostic-run identity and receipt design options, including D-02 keyed fingerprint implications, retention/deletion, schema manifest changes and crash recovery. Do not choose a physical table or perform DDL before owner approval.

## 8. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
