# G21 — unified external-operation contract harness

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: deterministic in-memory contract fake and synthetic tests; no runtime execution.

## Added files
- external_operation_contract_fakes.py — deterministic in-memory Repository/UoW fake with snapshot/rollback behavior, operation state transitions, audit validation, lease/fencing, bounded scans and notification uniqueness.
- tests/test_external_operation_contract_harness.py — 6 synthetic contract tests.

## Contract behaviors covered
1. prepare → claim → RUNNING → SUCCEEDED writes a matching audit event for every state transition.
2. An audit event with mismatched resulting status rejects operation insertion; UoW rollback leaves no partial operation/audit.
3. Stale fencing version rejects a worker attempting to advance an operation.
4. UNKNOWN operations are excluded from normal due queue.
5. PAYMENT operation acquires payment scope only and does not acquire product-generation lock.
6. Due scans are bounded and deterministic.

## Limits
The fake models transaction rollback in memory and checks service-level contracts only. It does not prove:
- SQLite BEGIN IMMEDIATE semantics;
- PostgreSQL row/advisory locks or independent-connection races;
- actual database rowcount/CAS behavior;
- crash recovery after network calls;
- real audit immutability enforced by database privileges.

No tests were executed. No runtime, DB, DDL, migration, Actions, Telegram/AI API, production, Neon, Infrlo, secrets or deployment were touched.

## Next
G22: pure migration fixture and quarantine report contract for legacy user_id-only rows. Use synthetic data only; do not profile or migrate a real database before D-07/D-08 and explicit permission.
