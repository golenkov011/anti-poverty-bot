# G507 — current-head AI legacy writer and callsite revalidation

- Date: 2026-12-31
- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Audited source HEAD: `b4bb6e6014ef83df77c13ba2e419f84f59e9cbf5`
- Related: G494, G499, G506, G497, G498, G201, G464, G467.
- Scope: current-head revalidation of the AI storage entry points, application runtime callsites, and their direct test dependencies. Documentation only.

## 1. Executive conclusion

The current-head scan confirms the ownership split recorded in G499:

- Live user `/ask` reservation and authorization are owned by the SQLite USER_DATA UoW.
- Live `/ask` denial release and successful settlement still call legacy transaction-owning storage functions.
- Live admin reconciliation still uses legacy direct-storage queue, prepare, claim and reconcile functions.
- Older direct reservation/quota/accounting helpers have no production caller in the inspected application source, but remain test dependencies. They are not approved for deletion.
- The provider adapter `answer_financial_question()` is live through `/ask`.
- No new production callsites for the legacy functions were found in the refreshed current-head scan.

This document does not claim that functions are globally unused outside the repository or that a function with no production caller is safe to remove. The repository-wide inventory method and limitations from G494 remain applicable; this pass revalidates the core runtime/storage/test surfaces at the G506 HEAD.

## 2. Current-head source surfaces inspected

The refreshed direct scan covered:
- `commercial.py` — runtime imports and handler call expressions;
- `commercial_storage.py` — all AI helper definitions and internal wrapper calls;
- `tests/test_commercial_storage.py` — direct imports and storage behavior tests;
- `tests/test_postgres_integration.py` — legacy PostgreSQL integration dependencies;
- `tests/test_ai_consent_uow.py` — live UoW capability tests;
- `tests/test_commercial_handlers.py` — admin handler mocks and interaction tests.

The earlier G494 inventory also inspected a broader set of application, adapter, lifecycle and test modules. This G507 pass supplements rather than silently replaces that broader inventory.

## 3. Current runtime callsite map

### 3.1 User-facing /ask

`commercial.py` imports:
- `fail_ai_request_by_id` and `settle_ai_request_by_id` from `commercial_storage.py` (imports around lines 63–64);
- `answer_financial_question` from `ai_assistant.py` (line 29).

Current direct call expressions:
- `commercial.py:4185` — `uow.ai_consent.reserve_ai_request(...)`;
- `commercial.py:4208` — `uow.ai_consent.authorize_ai_dispatch(...)`;
- `commercial.py:4215` — `fail_ai_request_by_id(request_id)` when dispatch authorization denies;
- `commercial.py:4222` — `answer_financial_question(...)` provider invocation;
- `commercial.py:4239` — `settle_ai_request_by_id(...)` after provider success;
- `commercial.py:4253` — `uow.ai_consent.authorize_ai_answer_delivery(...)`.

Ownership:
- Reservation: live SQLite USER_DATA capability.
- Dispatch and answer-delivery authorization: live SQLite USER_DATA capability, read/check only.
- Denial release: legacy direct-storage finalizer.
- Provider call: live external adapter call, outside DB transaction.
- Successful settlement: legacy direct-storage finalizer.

The split is a confirmed migration boundary, not a dead-code finding.

### 3.2 Administrative reconciliation

Current direct runtime call expressions:
- `commercial.py:1922` — `list_pending_ai_requests(limit=100)` for `/ai_requests_pending`;
- `commercial.py:1968` — `prepare_ai_request_reconciliation(...)` for `/ai_request_review`;
- `commercial.py:2023` — `claim_ai_request_reconciliation(...)` for `/confirm_ai_request`;
- `commercial.py:2039` — `reconcile_ai_request(...)` after a successful claim.

All four are live production dependencies. Do not remove them until the admin route has been migrated to the approved AI_EVIDENCE owner and the full current callsite scan has been repeated.

The admin flow continues to distinguish operator-entered evidence from an independent provider receipt. Migration must preserve that distinction.

## 4. Legacy function inventory at current HEAD

| Function | Current production caller | Current test/other dependency | Classification |
|---|---|---|---|
| `settle_ai_request_by_id()` | `commercial.py /ask`, after provider success | `tests/test_commercial_storage.py`, `tests/test_postgres_integration.py` | Live legacy finalizer; migrate before retirement |
| `fail_ai_request_by_id()` | `commercial.py /ask`, when dispatch check denies | `tests/test_commercial_storage.py`, `tests/test_postgres_integration.py` | Live legacy release wrapper; migrate before retirement |
| `_finish_ai_request()` | Called by the two wrappers above | Indirectly through wrapper tests | Internal legacy transaction owner; not independently removable |
| `list_pending_ai_requests()` | `commercial.py /ai_requests_pending` | `tests/test_commercial_storage.py`, PostgreSQL integration coverage | Live admin read-only query |
| `prepare_ai_request_reconciliation()` | `commercial.py /ai_request_review` | `tests/test_commercial_storage.py`; handler mocks | Live admin preparation |
| `claim_ai_request_reconciliation()` | `commercial.py /confirm_ai_request` | `tests/test_commercial_storage.py`; handler mocks | Live admin claim |
| `reconcile_ai_request()` | `commercial.py /confirm_ai_request` | `tests/test_commercial_storage.py`; handler mocks | Live admin evidence application |
| `begin_ai_request()` | No production call expression found in inspected application source | `tests/test_commercial_storage.py`; `tests/test_postgres_integration.py` | Legacy direct reservation helper; test dependency |
| `reserve_ai_request()` in `commercial_storage.py` | No production call expression found in inspected application source | `tests/test_commercial_storage.py`; `tests/test_postgres_integration.py` | Legacy direct quota/reservation helper; test dependency |
| `settle_ai_request()` | No production call expression found in inspected application source | `tests/test_commercial_storage.py` | Legacy aggregate-only finalizer; test dependency |
| `record_ai_cost()` | No production call expression found in inspected application source | `tests/test_commercial_storage.py` | Legacy aggregate-only accounting helper; test dependency |
| `consume_ai_quota()` | No production call expression found in inspected application source | `tests/test_commercial_storage.py` | Older request-count quota helper; test dependency |
| `can_spend_ai_budget()` | No production call expression found in inspected application source | `tests/test_commercial_storage.py` | Non-atomic budget precheck; test dependency |
| `answer_financial_question()` | `commercial.py /ask` | Provider adapter tests/mocks in the broader suite | Live provider adapter |
| `authorize_ai_dispatch()` | `commercial.py /ask` through UoW capability | `tests/test_ai_consent_uow.py` | Live UoW check; no durable invocation marker |
| `authorize_ai_answer_delivery()` | `commercial.py /ask` through UoW capability | `tests/test_ai_consent_uow.py` | Live UoW check; no durable delivery operation |

“ No production call expression found” is limited to the inspected application source at this commit. It is not proof against external scripts, downstream imports, operator tooling or future integrations.

## 5. Test dependency details

### 5.1 `tests/test_commercial_storage.py`

Imports legacy helpers including:
- `can_spend_ai_budget`, `consume_ai_quota`, `record_ai_cost`;
- `reserve_ai_request`, `settle_ai_request`, `begin_ai_request`;
- `settle_ai_request_by_id`, `fail_ai_request_by_id`;
- `list_pending_ai_requests`, `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation`, `reconcile_ai_request`.

Observed test clusters:
- around lines 2211 and 2481–2552: direct quota/budget helpers and reservation behavior;
- around lines 2901–2956: legacy request creation, pending queue, settlement and failure idempotency;
- around lines 4077–4205: manual reconciliation preparation, claim, stale/invalid confirmation and reserve preservation;
- around line 4974: additional reconciliation behavior.

These tests protect legacy behavior. They are not proof that the live `/ask` route uses the legacy reservation helper, nor proof that provider invocation is safely fenced.

### 5.2 `tests/test_postgres_integration.py`

Current direct imports include:
- `reserve_ai_request`;
- `begin_ai_request`;
- `settle_ai_request_by_id`;
- `fail_ai_request_by_id`;
- `list_pending_ai_requests`.

Observed direct test dependencies:
- around line 670: legacy direct reservation concurrency;
- around lines 1040–1067: legacy request creation, pending queue, settlement and failure;
- around lines 2161–2177: insufficient/missing reservation settlement cases.

These tests cover legacy direct-storage PostgreSQL code. They do not prove the live USER_DATA UoW or AI ExternalOperation/evidence lifecycle on PostgreSQL. G498 remains the authoritative coverage-boundary record.

### 5.3 `tests/test_ai_consent_uow.py`

Directly exercises UoW reservation and dispatch/delivery authorization. It is the relevant current test surface for the UoW checks, but the existing sequential tests do not create the interleaving between a committed authorization check and a later external provider/Telegram call.

### 5.4 `tests/test_commercial_handlers.py`

The current file mocks the admin queue, prepare, claim and reconcile functions. These tests cover handler response and call sequencing; they do not prove storage locking, provider evidence or lifecycle handoff.

## 6. Retirement and migration boundary

The following sequence remains required:

1. Keep all live behavior while the AI_DISPATCH, AI_EVIDENCE and AI_DELIVERY capabilities are implemented under their approved contracts.
2. Move the live `/ask` denial release and provider-success settlement from direct transaction-owning helpers into the purpose-bound AI_EVIDENCE owner.
3. Move the admin queue/prepare/claim/reconcile path to that evidence owner, preserving the operator-attestation versus provider-verified distinction.
4. Add concurrent revoke/close versus dispatch-marker/provider outcome tests, duplicate settlement tests, stale admin-claim tests and delivery-handoff tests.
5. Implement the concrete PostgreSQL AI capability adapter before claiming PostgreSQL parity; keep the application backend fail-closed until then.
6. Re-run a complete repository-wide callsite scan, including imports, scripts, tests, migration tooling and compatibility entry points.
7. Only then remove legacy helpers and obsolete tests. Do not delete test dependencies merely because no production caller was found.

## 7. Lock-order relevance

G506 now provides the current source-to-SQL map for the live AI and legacy reconciliation paths. This G507 inventory closes the function ownership side of that map at the same HEAD.

The combined evidence establishes:
- current live SQLite reservation is inside USER_DATA UoW;
- current live settlement/release and admin reconciliation remain direct-storage transaction owners;
- legacy PostgreSQL direct SQL is not a live PostgreSQL USER_DATA implementation;
- direct helper tests must remain until replacement behavior is proven;
- no single current AI transaction owner spans reserve, invocation, evidence settlement and delivery.

It does not establish a final lock order. The exact physical resource graph must still be derived from the future AI-specific adapter and every writer that will participate in it.

## 8. Verification boundary

- Source callsites and imports were inspected at HEAD `b4bb6e6014ef83df77c13ba2e419f84f59e9cbf5`.
- No source or test files were changed.
- No tests were run.
- No database, provider, Telegram, GitHub Actions, production configuration, merge or deployment was touched.
- This is a source inventory and migration map, not a global dead-code certificate.
