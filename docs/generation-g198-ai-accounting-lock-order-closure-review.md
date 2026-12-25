# G198 — AI Accounting Lock-Order Closure Review After G181

**Status:** documentation-only static review  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-24  
**Source baseline:** commercial_storage.py blob 9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17; commercial.py blob 7b5fdc0f84917926f5acb73321ba3a35fba60907; ai_assistant.py blob 09dde00bc9ecdabc917d8b17958996670fce72e0; tests/test_postgres_integration.py blob a5f09c7499cfe40c19d5d898bd32f70011e9590d  
**Related:** G180, G181, G197  
**Scope:** static review of AI reservation, settlement and operator-reconciliation lock acquisition after the G181 correction. No files other than this document were changed.

## 1. Executive conclusion

The reviewed current call paths show a consistent row-lock order for the durable AI request lifecycle:
- request settlement: ai_requests → ai_usage;
- operator reconciliation: ai_requests → ai_request_reconciliation_confirmations → ai_usage;
- reconciliation preparation: ai_requests → ai_request_reconciliation_confirmations;
- reconciliation claim: conditional update of the confirmation row only; it does not subsequently acquire the request or usage row in the same function.

The G181 inversion is therefore corrected at source level, and this focused review did not identify another reverse acquisition of the same request/confirmation/usage rows in the inspected functions.

This is not a proof over every SQL statement in the repository and is not runtime concurrency evidence.

## 2. Reviewed operation paths

### 2.1 Durable reservation: begin_ai_request()

The function obtains a PostgreSQL transaction-scoped advisory lock for the period, reads aggregate/user usage, updates or inserts the ai_usage aggregate, inserts a new ai_requests row, then commits.

It does not first lock an existing ai_requests row. Its order is therefore not the reverse of the settlement path's request → usage row order. The advisory lock is a separate serialization primitive; no inverse acquisition of that advisory lock was found in the inspected settlement/reconciliation functions.

### 2.2 Ordinary settlement: _finish_ai_request()

PostgreSQL locks the exact ai_requests row, validates reserved, then updates the matching ai_usage row, conditionally changes the request terminal state and commits.

Effective row order: ai_requests → ai_usage.

### 2.3 Reconciliation preparation

prepare_ai_request_reconciliation() locks the request row, reads the confirmation row, then upserts the confirmation and commits.

Effective row order: ai_requests → ai_request_reconciliation_confirmations.

### 2.4 Reconciliation claim

claim_ai_request_reconciliation() uses one conditional UPDATE against the confirmation table and commits. It does not subsequently lock ai_requests or ai_usage in that transaction. This can contend with prepare/reconcile on the confirmation row, but the inspected function does not create the reverse half of a row-lock cycle.

### 2.5 Reconciliation finalization

After G181, reconcile_ai_request() locks request → confirmation → usage, checks exact operator/outcome/usage evidence and row states, then performs guarded updates and commits once.

This now matches the first two locks of preparation and the request → usage order of ordinary settlement.

## 3. Legacy aggregate-only APIs

The inspected commercial_storage.py still defines older aggregate-only functions:
- reserve_ai_request();
- settle_ai_request();
- consume_ai_quota().

They do not use the durable per-request ledger in the same way as begin_ai_request() and _finish_ai_request(). In the inspected production handler files commercial.py and ai_assistant.py, the current /ask path imports and calls begin_ai_request() and settle_ai_request_by_id(); no call to those three legacy aggregate-only functions was found. The PostgreSQL integration test file still imports/calls reserve_ai_request() for a legacy aggregate quota test.

This is a maintenance and capability-boundary concern, not proof of a current production defect. Do not remove or alter these APIs without a separate scope approval and a complete repository-wide callsite inventory.

## 4. Findings

### G198-F01 — No additional inverse row-lock order found in reviewed durable AI paths

**Status:** closed at static-review level only.

The reviewed durable request lifecycle consistently acquires request before confirmation (where applicable) and usage last. No opposite request/confirmation or request/usage sequence was found in the inspected functions after G181.

**Limit:** no real PostgreSQL concurrency test was run.

### G198-F02 — Legacy aggregate-only functions remain present

**Severity:** MEDIUM / cleanup and migration concern.

The old APIs remain callable and have a test callsite, while the inspected /ask path uses the durable request ledger. Their long-term status and permitted use should be made explicit. This review does not authorize removal, migration or behavioral changes.

### G198-F03 — Global reservation advisory lock is a separate serialization domain

**Severity:** INFORMATIONAL.

begin_ai_request() serializes new reservations by period using a transaction-scoped advisory lock, while settlement/reconciliation serializes exact requests and aggregate rows. The inspected paths do not acquire these primitives in opposite order. Real PostgreSQL concurrency evidence is still required to validate behavior under mixed reservation/settlement load.

## 5. Acceptance and remaining evidence

The following remain open from G181:
- PG-181-01 through PG-181-06: two-connection PostgreSQL concurrency and rollback matrix;
- AI-181 functional negative-path and idempotency cases not covered by the focused fake test;
- SQLite regression execution.

G198 adds a future mixed-load scenario:
- G198-PG-01: concurrent begin_ai_request(), _finish_ai_request(), prepare, claim and reconcile across independent PostgreSQL connections; verify no deadlock, no double reservation release, and exact aggregate totals.

A fake connection or static SQL-order assertion cannot close this gate.

## 6. Next safe sequence

1. Obtain the already-requested separate approval to run local focused tests.
2. Run focused local SQLite/fake tests only; do not compile unless separately approved.
3. After local evidence, obtain separate approval for use of the designated Neon test branch and run the real PostgreSQL concurrency matrix.
4. Keep production, Actions, deployment and merge outside this work package.

## 7. Explicit non-actions

No source or test files changed. No tests or compile ran. No SQL or database connection was opened. No Neon, Telegram, AI provider, production, GitHub Actions, deployment, merge or PR workflow was touched.

**Conclusion:** G181 removes the identified inversion in the inspected durable AI path. G198 finds no second reverse row-lock sequence among the reviewed functions, but runtime PostgreSQL concurrency remains a release gate.