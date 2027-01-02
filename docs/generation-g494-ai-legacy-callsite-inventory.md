# G494 — AI legacy callsite inventory

Date: 2026-12-31  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Parent expected: `22c5679d766a153de2188724e34f9f30320c97aa`  
Status: source/test inventory only. No source or test changes.

Related: G42, G201, G463, G464, G467, G493.

## 1. Scope and method

A direct source inventory was performed against the integration branch, not the Graphify/main index. The inventory searched these exact AI entry points:

- `begin_ai_request`
- `reserve_ai_request`
- `settle_ai_request_by_id`
- `fail_ai_request_by_id`
- `prepare_ai_request_reconciliation`
- `claim_ai_request_reconciliation`
- `reconcile_ai_request`
- `answer_financial_question`
- `authorize_ai_dispatch`
- `authorize_ai_answer_delivery`

Inspected production modules included `commercial.py`, `commercial_storage.py`, `ai_assistant.py`, `transaction_uow.py`, `sqlite_user_data_capabilities.py`, `sqlite_transaction_session.py`, `postgres_transaction_session.py`, `bot.py`, `main.py`, `storage.py`, `transaction_manager.py`, payment and reminder services/adapters, generation and product repositories, lifecycle capabilities and supporting modules.

This is a literal call-expression inventory, not a proof against dynamically generated calls, reflective dispatch, external maintenance scripts or out-of-repository callers. Imports and direct call expressions were distinguished.

## 2. Live runtime callsites

### `commercial.py`

The current production handler is the only direct runtime caller found for the legacy settlement/reconciliation functions and provider adapter:

- Lines 1968, 2023, 2039: admin reconciliation calls `prepare_ai_request_reconciliation()`, `claim_ai_request_reconciliation()`, `reconcile_ai_request()`.
- Line 4185: `/ask` reserves through `uow.ai_consent.reserve_ai_request()`.
- Line 4208: `/ask` checks `uow.ai_consent.authorize_ai_dispatch()`.
- Line 4215: denied dispatch calls legacy `fail_ai_request_by_id()`.
- Line 4222: `/ask` calls `answer_financial_question()`.
- Line 4239: `/ask` calls legacy `settle_ai_request_by_id()`.
- Line 4253: `/ask` checks `uow.ai_consent.authorize_ai_answer_delivery()`.

The line numbers refer to the branch snapshot at parent commit `22c5679d766a153de2188724e34f9f30320c97aa`; future edits may move them.

### Capability definitions

- `transaction_uow.py` defines `reserve_ai_request()`, `authorize_ai_dispatch()` and `authorize_ai_answer_delivery()` on the UoW capability surface.
- `sqlite_user_data_capabilities.py` implements these three methods.
- These definitions are not additional runtime callsites of the legacy storage functions.
- No PostgreSQL AI implementation for these methods was found in the inspected PostgreSQL transaction session. Do not infer PostgreSQL AI parity from shared protocol declarations.

## 3. Legacy storage entry points

`commercial_storage.py` defines:

- `begin_ai_request()` at line 2774;
- `settle_ai_request_by_id()` at line 2902;
- `fail_ai_request_by_id()` at line 2911;
- `prepare_ai_request_reconciliation()` at line 2984;
- `claim_ai_request_reconciliation()` at line 3037;
- `reconcile_ai_request()` at line 3067;
- storage-level `reserve_ai_request()` at line 3160.

The direct production callsite scan found no call to `begin_ai_request()` or storage-level `reserve_ai_request()` in the inspected runtime modules. They remain defined and test-covered, so they are not dead-code candidates for deletion until broader imports, scripts and maintenance entry points are checked.

The old settlement/failure/reconciliation functions are live through `commercial.py`; they cannot be removed before the handler migration and all-caller recheck.

## 4. Test dependencies and current coverage

### `tests/test_ai_consent_uow.py`

Directly exercises UoW reservation, dispatch authorization and answer-delivery authorization. The current suite contains sequential checks around revoke and delivery authorization. This does not prove a concurrent transaction interleaving between authorization and external provider/Telegram I/O.

### `tests/test_commercial_storage.py`

Imports and exercises legacy storage APIs. Direct callsites include:

- storage reservation concurrency and quota tests;
- `begin_ai_request()` followed by settlement/failure;
- manual reconciliation prepare/claim/confirm flows;
- duplicate and invalid terminal transitions;
- failure cases for missing or insufficient reservation rows.

These tests preserve behavior of the old storage API. They do not prove that the live handler is safe against concurrent revoke/close, and they do not prove provider-side evidence.

### `tests/test_commercial_handlers.py`

Mocks admin reconciliation functions in handler tests. These verify handler interaction and response paths, not the storage transaction's Authorization Fence ordering or real provider evidence.

### Test execution status

No tests were run during this inventory. Existing test definitions are not reported as passing.

## 5. Migration and removal boundary

1. Keep the current `/ask` and admin behavior unchanged until the new AI_DISPATCH, AI_EVIDENCE and AI_DELIVERY capability contracts and their owner/legal gates are resolved.
2. Introduce focused tests for the new path before implementation.
3. Migrate the live handler's UoW reservation/dispatch/provider/settlement/delivery sequence as one controlled cutover; do not dual-write legacy and new accounting.
4. Migrate the admin reconciliation handler to AI_EVIDENCE while preserving operator-attestation versus provider-verified evidence classes.
5. Keep legacy storage tests while legacy functions have callers. Add migration tests before removing or rewriting old semantics.
6. Re-run a repository-wide callsite inventory, including import aliases and test/maintenance tooling, before deleting any legacy function.
7. Only then remove legacy helpers and obsolete tests, with owner approval.

## 6. Findings

- The live runtime AI path is concentrated in `commercial.py`.
- UoW reservation and authorization are live; legacy settlement/failure and admin reconciliation remain live direct-storage calls.
- `begin_ai_request()` and storage-level `reserve_ai_request()` appear to have no direct runtime call expressions in the inspected production modules, but remain test dependencies.
- No evidence was found that PostgreSQL has an implemented AI capability equivalent to SQLite.
- The current tests do not establish the concurrent fence/provider/delivery guarantees required by G201 and G464.

**Status:** inventory only. No source, tests, SQL, migrations, database, provider, Telegram, CI, merge or deployment changes were made or run.
