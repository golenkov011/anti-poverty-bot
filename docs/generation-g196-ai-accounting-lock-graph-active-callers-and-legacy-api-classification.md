# G196 — AI Accounting Lock Graph, Active Callers and Legacy API Classification

**Date:** 2026-12-24  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Status:** read-only static source audit; documentation only; no implementation authorized.

## 1. Purpose

G196 deepens G195's AI resource inventory by tracing every AI accounting table reference in the current commercial_storage.py snapshot, then checking the current runtime/test caller files for corresponding API usage.

It has three goals:
- confirm whether G181's request → confirmation → usage lock-order correction still targets the exact current source;
- distinguish current bot call paths from legacy/compatibility storage APIs;
- identify any additional lock/transaction hazards that should not be hidden inside the narrow G181 patch.

This is static analysis only. It does not claim a live deadlock, data corruption or production incident.

## 2. Exact source snapshot

| File | Blob SHA | Scope |
|---|---|---|
| commercial_storage.py | 60647b6dc62fd9d893e796fe3b53d9947ad2ef2a | All SQL references to ai_requests, ai_request_reconciliation_confirmations, ai_usage |
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 | Runtime imports and callsites for AI reservation, settlement and admin reconciliation |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | Direct AI storage API callsite scan |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | Direct AI storage API callsite scan |
| tests/test_postgres_integration.py | a5f09c7499cfe40c19d5d898bd32f70011e9590d | Integration-test references to AI accounting APIs |

The callsite scan is limited to these named files and the current branch snapshot. It is not a repository-wide proof that no indirect or dynamically imported caller exists.

## 3. Table-reference inventory

The source scan found the following AI accounting functions referencing the three target tables.

| Function | Table(s) referenced | Purpose |
|---|---|---|
| init_commercial_db | all three | DDL creation |
| can_spend_ai_budget | ai_usage | Read-only monthly cost check |
| record_ai_cost | ai_usage | Legacy aggregate cost update |
| begin_ai_request | ai_usage, ai_requests | Current durable reservation and request creation |
| _finish_ai_request | ai_requests, ai_usage | Current request-level settlement/release |
| prepare_ai_request_reconciliation | ai_requests, confirmation table | Admin review preparation |
| claim_ai_request_reconciliation | confirmation table | Conditional claim to processing |
| reconcile_ai_request | all three | Admin-attested final accounting |
| reserve_ai_request | ai_usage | Legacy aggregate-only reservation |
| settle_ai_request | ai_usage | Legacy aggregate-only settlement |
| consume_ai_quota | ai_usage | Legacy quota-only increment |
| revoke_privacy_consent | all three | Deletes user AI/accounting rows and linked confirmation metadata |
| delete_account_data | all three | Deletes user AI/accounting rows and linked confirmation metadata |

This is a static reference inventory. It does not imply that each function is used by the current runtime.

## 4. Current caller classification

### 4.1 Bot runtime in the inspected files

The current commercial.py imports and calls:
- begin_ai_request() from the /ask path;
- settle_ai_request_by_id() after the provider result;
- prepare_ai_request_reconciliation() from the admin review path;
- claim_ai_request_reconciliation() from the admin confirmation path;
- reconcile_ai_request() from the admin finalization path.

The inspected ai_assistant.py and main.py contain no direct references to the listed storage APIs.

### 4.2 Legacy/compatibility APIs

In the inspected runtime and integration-test files:
- reserve_ai_request() appears in tests/test_postgres_integration.py, but no direct caller was found in commercial.py, ai_assistant.py or main.py;
- settle_ai_request() has no direct caller in those inspected files;
- record_ai_cost(), can_spend_ai_budget() and consume_ai_quota() have no direct caller in those inspected files.

These functions remain present in commercial_storage.py. Their lack of a direct caller in the inspected files is not authorization to delete them. Before any removal or API consolidation, search the full repository, scripts, migrations, tests and external entry points.

### 4.3 Test coverage implication

The PostgreSQL integration test file imports reserve_ai_request() and uses it in an integration case. It also exercises begin_ai_request() and settle_ai_request_by_id().

Therefore the legacy aggregate-only reservation API still has a test-level dependency, even though no direct production caller was found in the inspected runtime files. This is a compatibility/test-surface fact, not proof that the legacy API is safe or unsafe in production.

## 5. Exact lock graph

### 5.1 Current request reservation

begin_ai_request():
- PostgreSQL: acquires a transaction-scoped advisory lock derived from the monthly reservation period;
- SQLite: begins BEGIN IMMEDIATE;
- reads global monthly totals and the user's ai_usage row;
- upserts the user's ai_usage reservation;
- inserts the ai_requests row;
- commits.

The advisory lock is a global monthly-budget serialization resource, not a per-user consent/close fence.

### 5.2 Current provider settlement

_finish_ai_request() (reached through the request-ID settlement API):
- PostgreSQL: locks the exact ai_requests row first;
- reads/updates the matching ai_usage aggregate;
- conditionally transitions the request from reserved to a terminal status;
- commits once.

The observed PostgreSQL row order is request → usage, consistent with G181's proposed reconciliation order.

### 5.3 Reconciliation prepare

prepare_ai_request_reconciliation():
- PostgreSQL locks ai_requests(request_id);
- reads the confirmation row;
- upserts ai_request_reconciliation_confirmations(request_id);
- commits.

Effective row-lock order: request → confirmation.

### 5.4 Reconciliation claim

claim_ai_request_reconciliation():
- conditionally updates only the confirmation row from pending to processing;
- commits;
- does not subsequently lock the request row in this function.

The claim is a separate transaction from final reconciliation. The finalizer must revalidate exact confirmation and request state.

### 5.5 Reconciliation finalize — confirmed inversion

reconcile_ai_request() currently:
- PostgreSQL locks the confirmation row first;
- then locks the request row;
- then locks the usage aggregate;
- validates exact admin, confirmation payload and request status;
- adjusts usage and conditionally updates request/confirmation;
- commits once.

Effective order: confirmation → request → usage.

This is opposite to the prepare path's first two locks and can form the G180/G181 deadlock cycle for the same request.

### 5.6 Revocation/deletion

revoke_privacy_consent() and delete_account_data():
- open independent storage transactions;
- delete confirmation metadata selected through the user's ai_requests;
- delete ai_usage and ai_requests by user;
- commit with other cleanup operations.

Neither function acquires the AI request row locks or a shared user authorization/close fence before deleting these rows. This supports G184/G192's in-flight evidence race finding. No new incident is asserted.

## 6. G181 patch remains precisely scoped

The fetched commercial_storage.py blob SHA exactly matches G181's recorded source baseline: 60647b6dc62fd9d893e796fe3b53d9947ad2ef2a.

The narrow G181 proposal therefore still maps to the current branch snapshot:

- only commercial_storage.py::reconcile_ai_request();
- PostgreSQL branch only: acquire ai_requests(request_id) before ai_request_reconciliation_confirmations(request_id);
- then acquire ai_usage(user_id, period);
- retain all validation, rowcount checks, usage arithmetic and one final commit;
- leave SQLite BEGIN IMMEDIATE behavior unchanged;
- no schema change is indicated by this lock inversion alone.

The target order is:

1. request row;
2. confirmation row;
3. usage row;
4. existing conditional updates.

G196 does not authorize this patch or test edits. G181's separate approval boundary remains in force.

## 7. Additional findings and boundaries

### G196-F01 — HIGH: reconciliation lock inversion remains present in the exact current source

The current source still has confirmation → request → usage in the finalizer while prepare uses request → confirmation. G181's minimal fix remains relevant and unimplemented in the inspected blob.

### G196-F02 — HIGH: revocation deletes in-flight AI evidence without a shared fence

The revoke/delete functions delete the request and usage rows that _finish_ai_request() needs for later settlement. G184/G192 already describe the resulting risk; G196 confirms the relevant storage call graph in this source snapshot.

### G196-F03 — MEDIUM: aggregate-only legacy APIs remain in source

The legacy functions mutate ai_usage without a durable per-request record. Their direct runtime use was not found in the inspected files, but reserve_ai_request() is still exercised by the PostgreSQL integration suite. Do not silently remove or expand these APIs as part of G181.

### G196-F04 — MEDIUM: monthly advisory lock is not consent serialization

The reservation lock in begin_ai_request() protects monthly global budget/quota reservation. It does not serialize with privacy revoke, AI revoke, version-bound consent acceptance or G34 close.

### G196-F05 — MEDIUM: no repository-wide caller closure claimed

The callsite scan covers commercial.py, ai_assistant.py, main.py and tests/test_postgres_integration.py. A full-repository symbol/callgraph search is still required before deprecating legacy APIs or declaring every caller migrated.

## 8. Required next actions and permissions

Safe next work:
- preserve G181 as the exact minimal patch specification;
- perform a repository-wide read-only search for all legacy AI accounting API references;
- prepare a source/test approval request for the one-function G181 correction;
- keep the G192/G194 consent fence and in-flight evidence work as separate work packages.

Separate explicit approval is required before:
- editing commercial_storage.py;
- adding or editing tests;
- running compile or tests;
- using Neon/PostgreSQL or any database;
- GitHub Actions;
- Telegram/AI provider API calls;
- production, deployment, merge or PR workflow changes.

## 9. Explicit non-actions and readiness

Documentation-only static audit:
- no source or test files changed;
- no schema or migration changed;
- no compile or tests run;
- no database/Neon branch inspected or modified;
- no Telegram or AI provider API called;
- no GitHub Actions run;
- no production, deployment, merge or PR workflow action performed.

**Conclusion:** G181's one-function lock-order correction remains accurately scoped to the current source snapshot. The wider AI storage surface includes legacy aggregate APIs and deletion paths that need separate treatment; they must not be mixed into the narrow deadlock patch. PostgreSQL AI reconciliation is not established as deadlock-safe, and AI/production readiness remains NOT ESTABLISHED.
