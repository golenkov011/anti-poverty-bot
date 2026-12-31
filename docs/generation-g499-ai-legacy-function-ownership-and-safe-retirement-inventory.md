# G499 — AI legacy-function ownership and safe retirement inventory

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `0105247374b96fdd47cd072258847dc546d781fc`
Scope: source-callsite inventory for AI quota, reservation, settlement and manual reconciliation functions. Documentation-only. No source, tests, SQL/schema/migrations, database, provider, Telegram, Actions, merge or deployment changes.

Related contracts: G42, G201, G464, G467, G496, G497, G498.

## 1. Executive conclusion

The AI storage layer contains several overlapping generations of quota/accounting code. They do not all have the same runtime status.

- The live user-facing `/ask` route uses the new SQLite USER_DATA UoW for reservation and authorization, but still calls legacy direct-storage `fail_ai_request_by_id()` and `settle_ai_request_by_id()` to finalize the reservation.
- The live administrative recovery path uses `list_pending_ai_requests()`, `prepare_ai_request_reconciliation()`, `claim_ai_request_reconciliation()`, and `reconcile_ai_request()`. These are still live and cannot be removed as dead code.
- `begin_ai_request()`, direct `reserve_ai_request()`, `settle_ai_request()`, `record_ai_cost()`, `consume_ai_quota()`, and `can_spend_ai_budget()` have no production callsite identified in the inspected application source. They remain exercised by tests or are standalone legacy helpers.
- The new UoW reservation method `SQLiteUserDataAIConsentCapability.reserve_ai_request()` is the live reservation owner on SQLite.
- There is no single current AI accounting owner: reservation, dispatch authorization, settlement, manual reconciliation, and delivery are split across the UoW and direct storage layer.

Do not delete or bulk-replace legacy functions yet. First migrate the live settlement and admin reconciliation callsites to an approved AI_EVIDENCE capability, then remove legacy helpers only after a repository-wide callsite/test/compatibility check.

## 2. Function ownership and callsite classification

| Function / method | Current production caller | Test/other usage | Classification |
|---|---|---|---|
| `SQLiteUserDataAIConsentCapability.reserve_ai_request()` | `commercial.py` `/ask` | `tests/test_ai_consent_uow.py` | Live reservation path; SQLite UoW |
| `authorize_ai_dispatch()` | `commercial.py` `/ask` | UoW tests | Live read/check only; no durable invocation marker |
| `authorize_ai_answer_delivery()` | `commercial.py` `/ask` | UoW tests | Live read/check only; no durable Telegram delivery operation |
| `settle_ai_request_by_id()` | `commercial.py` `/ask` after provider success | Storage and PostgreSQL integration tests | Live legacy finalizer; opens its own DB transaction |
| `fail_ai_request_by_id()` | `commercial.py` `/ask` when dispatch authorization denies | Storage tests | Live legacy release wrapper; opens its own DB transaction |
| `list_pending_ai_requests()` | `/ai_requests_pending` | Storage tests | Live admin read-only queue |
| `prepare_ai_request_reconciliation()` | `/ai_request_review` | Storage tests | Live admin two-step preparation |
| `claim_ai_request_reconciliation()` | `/confirm_ai_request` | Storage tests | Live admin confirmation claim |
| `reconcile_ai_request()` | `/confirm_ai_request` | Storage and PostgreSQL integration tests | Live admin settlement/release |
| `begin_ai_request()` | No production callsite identified | Storage and PostgreSQL integration tests | Legacy direct reservation helper; test-only use found |
| `reserve_ai_request()` in `commercial_storage.py` | No production callsite identified | Storage and PostgreSQL integration tests | Legacy direct quota helper; test-only use found |
| `settle_ai_request()` | No production callsite identified | No production caller identified in inspected source | Legacy aggregate-only finalizer |
| `record_ai_cost()` | No production callsite identified | No production caller identified in inspected source | Legacy aggregate-only accounting helper |
| `consume_ai_quota()` | No production callsite identified | No production caller identified in inspected source | Older request-count-only quota helper |
| `can_spend_ai_budget()` | No production callsite identified | No production caller identified in inspected source | Read-only budget precheck; not an atomic reservation |
| `_finish_ai_request()` | Called by `settle_ai_request_by_id()` and `fail_ai_request_by_id()` | Indirect tests through wrappers | Shared legacy transaction-owning finalizer |

“Not identified” is deliberately narrower than “proven unused everywhere”: it means no production caller was found in the application modules and imports inspected for this inventory. Before deletion, repeat the search across the entire repository, scripts, migrations, deployment entry points and external integrations.

## 3. Current live call chains

### 3.1 User-facing `/ask`

1. `commercial.py` imports `settle_ai_request_by_id` and `fail_ai_request_by_id` from `commercial_storage.py`.
2. `/ask` opens USER_DATA UoW and calls `uow.ai_consent.reserve_ai_request()`.
3. A second USER_DATA UoW calls `authorize_ai_dispatch()`.
4. If authorization is denied, the route calls legacy `fail_ai_request_by_id()`.
5. If allowed, provider I/O runs outside a DB transaction.
6. On provider success, the route calls legacy `settle_ai_request_by_id()`.
7. A third USER_DATA UoW calls `authorize_ai_answer_delivery()`.
8. Telegram send runs after that UoW commits.

The settlement and release calls are the only live user-facing dependency on the old direct finalizer. They are the first required migration targets for AI_EVIDENCE.

### 3.2 Administrative reconciliation

- `/ai_requests_pending` calls `list_pending_ai_requests(limit=100)`.
- `/ai_request_review REQUEST_ID` calls `prepare_ai_request_reconciliation()`.
- `/confirm_ai_request ...` calls `claim_ai_request_reconciliation()`, then `reconcile_ai_request()`.
- The admin UI explicitly labels entered usage/cost as an operator attestation, not an independent provider receipt.
- A failed outcome is accepted only when the operator confirms in the provider cabinet that the request was not billed.
- The pending queue intentionally does not auto-release reservations.

This path is operationally live and must be migrated deliberately. A new AI_EVIDENCE design must preserve two-step operator confirmation or replace it with an equally safe, explicitly approved workflow. It must not turn a manual attestation into provider-verified evidence.

## 4. Legacy helper behavior and risks

### 4.1 `begin_ai_request()` and `reserve_ai_request()`

Both functions independently reserve quota using direct connections and their own transaction boundaries. Their PostgreSQL paths use a transaction-scoped advisory lock keyed by a string containing the period. Their global aggregate is still derived from user-scoped `ai_usage` rows.

These functions are not the live `/ask` reservation path. Their lock key does not encode the full G42 logical bucket key `(period, provider_code, model_route, currency_basis)`; they should not be used as the blueprint for the future project-owned accounting bucket.

### 4.2 `_finish_ai_request()`

This function owns a separate database transaction:
- PostgreSQL locks the `ai_requests` row with `SELECT ... FOR UPDATE`.
- SQLite begins `BEGIN IMMEDIATE`.
- It conditionally subtracts the exact reserve from the matching `ai_usage` row and adds the actual amount only for `settled`.
- It updates the request only if it is still `reserved`.
- It commits only after both updates affect exactly one row.

The compare-and-update behavior protects against duplicate terminal settlement of one retained request. It does not acquire the Authorization Fence, preserve an independent project-owned accounting event, or prove that a provider invocation occurred. A row deleted during revoke/close cannot be settled through this function.

### 4.3 Admin reconciliation transaction order

Observed PostgreSQL method-level order:
- `prepare_ai_request_reconciliation()`: lock `ai_requests` row, then read/upsert `ai_request_reconciliation_confirmations`.
- `claim_ai_request_reconciliation()`: conditional UPDATE of the confirmation row; no request-row lock in this method.
- `reconcile_ai_request()`: lock `ai_requests` row, then lock confirmation row, then lock matching `ai_usage` row; update usage, request, then confirmation status.

SQLite uses `BEGIN IMMEDIATE`, so these row-level orderings do not provide a PostgreSQL lock-order proof. The PostgreSQL methods are legacy direct-storage transactions and do not acquire the Authorization Fence.

The admin's first and second steps are separate transactions. A confirmation can become stale or a user lifecycle transition can occur between them. The current source relies on request state and short-lived confirmation checks; it does not provide an AI evidence handoff that survives user-row deletion.

## 5. Safe retirement sequence

1. Preserve all current live routes and admin behavior while defining the AI_DISPATCH / AI_EVIDENCE / AI_DELIVERY contract.
2. Implement a caller-owned AI_EVIDENCE UoW with an explicit Authorization Fence policy and durable operation identity. Do not call direct transaction-owning helpers from inside it.
3. Move provider-success settlement and pre-dispatch denial release to that UoW. Provider timeout remains UNKNOWN; do not call the failed/release transition on an ambiguous provider outcome.
4. Move admin pending-list, prepare, claim and reconcile to the same evidence owner, preserving the operator-attestation distinction.
5. Add tests for duplicate settlement, stale/competing admin confirmations, revoke/close during in-flight provider operation, unknown provider result, and lifecycle evidence handoff.
6. Add independent-connection PostgreSQL tests only after the concrete PostgreSQL capability builder and SQL adapters exist.
7. Search all repository paths and public imports again. Remove legacy functions only when no production, test fixture, migration, script or compatibility caller depends on them.
8. Remove or rewrite obsolete tests only after replacement tests cover the same safety guarantees. Do not weaken assertions to make the migration pass.

## 6. Explicit non-goals and blockers

This inventory does not:
- select the final AI lock order;
- approve D-05/O-113 evidence retention scope or duration;
- settle O203-06 quota semantics;
- decide whether a Telegram answer already authorized before revoke may still be sent;
- approve any database schema or migration;
- enable PostgreSQL for the live AI route;
- authorize changes to production, provider credentials, Telegram, or deployment.

## 7. Verification status

This is a source-inspection artifact. Existing function definitions, imports, and callsites were inspected; tests were not run. No runtime behavior changed. The inventory is a migration map, not a claim that all legacy helpers have been proven globally unused.
