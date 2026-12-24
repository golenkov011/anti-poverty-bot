# G278 — WP01-C1 manager-level failure-path test extension packet

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Baseline HEAD before this document: `85861623159d7ebd92729ea5f2f51d706858555e`  
Type: test design and permission boundary only. No test/source implementation.

## 1. Purpose

G277 identified coverage gaps where the SQLite session adapter was tested directly but the complete `DefaultTransactionManager` orchestration path was not. This packet converts those gaps into a minimal, deterministic test-only change.

Target file: `tests/test_sqlite_transaction_session.py`  
Target implementation: current `sqlite_transaction_session.py` and `transaction_manager.py`, unchanged.

## 2. Exact proposed test additions

### T01 — manager READINESS end-to-end

Create a manager using the existing SQLite factory and readiness builder. Enter `readiness_unit_of_work()`; assert the readiness capability is present, the underlying connection has `PRAGMA query_only=1`, and a write statement is rejected. On clean exit assert exactly one commit, zero rollback, one close.

Purpose: verify the manager selects the read-only backend path and does not accidentally expose payment capabilities.

### T02 — capability-builder exception

Inject a builder that raises a sentinel exception when called for PREPARE. Enter the payment UoW and assert the sentinel remains primary, rollback is attempted once, and close is attempted once. Assert the body is never entered.

Purpose: verify failures after successful begin but before yielding the UoW are cleaned up.

### T03 — wrong capability composition through manager

Inject a builder returning an invalid payment capability object. Enter the payment UoW and assert the manager rejects it, rolls back once, closes once, and does not enter the body.

Purpose: test the manager's runtime protocol validation and cleanup together, not just adapter return-type validation.

### T04 — close failure after successful body/commit

Inject a connection whose close raises. Exit a clean payment UoW and assert the close failure is surfaced to the caller, commit happened once, and close was attempted once.

Purpose: cover the path where no primary body/commit exception exists and cleanup failure must not be silently lost.

### T05 — setup failure before BEGIN

Inject failure on the first `PRAGMA foreign_keys = ON` statement. Run through the manager and assert the original setup exception is preserved, rollback is not attempted because no transaction began, and close is attempted once.

Purpose: distinguish setup failure from a failure after `BEGIN IMMEDIATE` has started.

### T06 — failed-begin rollback failure containment

Use the existing begin-after-start and rollback-failure injection. Assert the original begin exception remains primary, rollback is attempted once, close is attempted once, and subsequent use of the closed SQLite connection raises `sqlite3.ProgrammingError`.

Purpose: strengthen the assertion that manager-owned close is the final containment boundary. Do not inspect or infer a durable commit outcome.

## 3. Scope and exclusions

If approved, modify only `tests/test_sqlite_transaction_session.py` by adding the six tests and only the minimal local test helper needed for deterministic failure injection.

No changes to:
- `sqlite_transaction_session.py`;
- `transaction_manager.py`;
- `transaction_uow.py`;
- production modules, repositories, handlers or workers;
- schema, DDL, migrations or configuration;
- any other test file.

No compile, lint, test execution, GitHub Actions, database/Neon, Telegram/provider, production, deployment, merge, or PR workflow operation is included in this packet.

## 4. Execution gate

Test authoring and test execution are separate permissions.

After test-authoring approval and source readback, a second explicit approval is required to run exactly:

```bash
pytest -q tests/test_sqlite_transaction_session.py
```

No other tests or commands are implied. GitHub Actions remains unavailable under the current project restriction until 2027-01-01 unless separately authorized.

## 5. Acceptance criteria

- Exactly six new test functions, no production/source changes.
- Each failure test asserts primary exception identity/type and exact rollback/close call counts.
- No sleeps, network, external service, real user data, environment secrets or production paths.
- Final test-file SHA and commit are recorded after readback.
- No claim of passing tests until the separately approved pytest command actually runs successfully.

## 6. Current status

This is a permission packet only. No test code has been added and no tests have been executed. WP01-C1 remains statically reviewed but not runtime-verified.
