# G197 — G181 Post-Change Static Verification and Remaining Acceptance Gates

**Status:** static source/test review completed; runtime verification pending  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review date:** 2026-12-24  
**Source:** `commercial_storage.py`, fetched from the target branch, blob `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`  
**Test source:** `tests/test_commercial_storage.py`, fetched from the same branch  
**Related specifications:** G180 and G181  
**Scope:** read-only verification of the narrow lock-order patch and its focused regression test. No files were changed by this review.

## 1. Result

The current source implements the intended PostgreSQL order:

1. lock the exact `ai_requests` row by `request_id`;
2. lock the exact `ai_request_reconciliation_confirmations` row by `request_id`;
3. lock the exact `ai_usage` row by `(user_id, period)`;
4. perform the existing conditional accounting and state updates in the same connection/transaction;
5. commit once after all conditional updates succeed.

The SQLite branch still executes `BEGIN IMMEDIATE` and retains its prior confirmation-then-request read order. The patch is narrowly scoped to the PostgreSQL branch's first two row locks.

**Static conclusion:** the source-level lock inversion identified in G180-F01 is corrected in the inspected function. This is not yet proof of deadlock-free runtime behavior.

## 2. Source verification

The inspected `reconcile_ai_request()` preserves:

- request/admin/outcome/token/cost input validation;
- rejection of non-zero usage for a confirmed unbilled failure;
- exact confirmation identity and `processing` state checks;
- exact request `reserved` state check;
- reservation sufficiency check before accounting;
- conditional usage update with a reservation lower-bound predicate;
- conditional request transition from `reserved`;
- conditional confirmation transition from `processing`;
- rowcount checks after each conditional update;
- one final commit, reached only after all checks pass.

No schema, SQL data shape, pricing rule, quota rule, provider call or external side effect was introduced by this correction.

## 3. Regression test verification

The focused test in `tests/test_commercial_storage.py` is parameterized for two outcomes:

- `settled` with non-zero token and cost values;
- `failed` with zero usage and cost.

It substitutes an isolated fake connection, forces the backend selector to PostgreSQL, records executed SQL, and asserts that the three `SELECT ... FOR UPDATE` statements occur in request → confirmation → usage order. It also checks that the transaction reaches `commit()`.

This test is useful as a deterministic SQL-order regression guard. It does not create two real PostgreSQL transactions and does not exercise actual row-lock scheduling.

## 4. Remaining acceptance gaps

The following G181 acceptance items remain unverified:

- PG-181-01: concurrent prepare and reconcile for the same request on two independent PostgreSQL connections;
- PG-181-02: two concurrent reconciliation attempts, proving at-most-once reservation finalization;
- PG-181-03: reconciliation racing with `_finish_ai_request()`;
- PG-181-04: prepare racing with `claim_ai_request_reconciliation()`;
- PG-181-05: unrelated requests for the same user/month under real PostgreSQL accounting contention;
- PG-181-06: injected failure after each write with verified transaction rollback.

The focused fake test also does not cover the full AI-181 functional matrix, especially missing/mismatched rows, wrong admin, stale states, insufficient reservation, duplicate reconciliation and failure after partial writes.

No test result is asserted in this document: the test has been inspected but not run.

## 5. Risk and release interpretation

- The known source-level lock-order cycle is removed from the inspected `reconcile_ai_request()` path.
- A fake connection test cannot establish PostgreSQL concurrency safety.
- SQLite behavior has been preserved by inspection, but no SQLite regression test was run as part of this review.
- PostgreSQL AI reconciliation must remain marked **runtime-unverified** until the concurrency and rollback gates pass.
- Do not use this static result as a basis to claim full AI accounting, consent/revocation, or production readiness.

## 6. Next controlled actions

The next execution stages require separate explicit approval:

1. run the focused local regression test and relevant existing SQLite tests;
2. if those pass, use only the already designated Neon test branch for the real PostgreSQL concurrency matrix, after separate explicit approval for database access;
3. record database version, isolation level, connection interleavings, SQLSTATEs, final rows and rollback evidence;
4. do not run GitHub Actions before the quota reset unless separately authorized.

No production branch, production database, Telegram API, AI provider, deployment, merge or PR workflow is part of these stages.

## 7. Explicit non-actions

This review made no source, test, schema or migration changes. It did not run tests or compile, open a database connection, call Telegram or an AI provider, run GitHub Actions, change Neon, deploy, merge, or modify PR workflow state.

**Conclusion:** G181's narrow source correction and the SQL-order regression assertion are present in the inspected branch. The remaining blocker is runtime evidence, particularly real PostgreSQL concurrency and rollback behavior.
