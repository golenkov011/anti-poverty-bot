# G181 — AI Reconciliation Lock Inversion: Minimal Remediation and Acceptance

**Status:** documentation-only remediation specification  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-23  
**Source baseline:** `commercial_storage.py`, blob `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a`  
**Related audit:** G180  
**Scope:** specify the smallest safe correction for the PostgreSQL row-lock inversion in AI request reconciliation. No source, test, schema, database or production changes were made.

## 1. Decision summary

G180-F01 is confirmed by the exact source:
- `prepare_ai_request_reconciliation()` locks `ai_requests` first, then writes `ai_request_reconciliation_confirmations`;
- `reconcile_ai_request()` locks `ai_request_reconciliation_confirmations` first, then locks `ai_requests`.

**Recommended minimal correction:** change only the PostgreSQL lock acquisition order in `reconcile_ai_request()` so it locks the exact `ai_requests` row first, then the exact confirmation row, then the `ai_usage` row. This matches the prepare path's request → confirmation order and preserves the existing state validation and atomic accounting logic.

No schema change is indicated by this finding. The SQLite path already obtains `BEGIN IMMEDIATE` before reading either row and should remain behaviorally unchanged.

This is a proposed source patch, not an approved implementation. No source or test edits are authorized by this document.

## 2. Exact source evidence

### 2.1 Prepare path

At source lines approximately 3033–3080, `prepare_ai_request_reconciliation()`:
1. starts a transaction on first PostgreSQL statement;
2. executes `SELECT ... FROM ai_requests WHERE request_id=? FOR UPDATE`;
3. reads the confirmation row;
4. upserts `ai_request_reconciliation_confirmations`;
5. commits.

Its effective row-lock order is:

`ai_requests(request_id) → ai_request_reconciliation_confirmations(request_id)`

### 2.2 Reconcile path

At source lines approximately 3116–3198, `reconcile_ai_request()` currently:
1. locks `ai_request_reconciliation_confirmations`;
2. locks `ai_requests`;
3. locks `ai_usage(user_id, period)`;
4. validates the pending review and reserved request;
5. removes the exact reserved amount from usage and adds actual usage;
6. conditionally marks the request settled/failed;
7. marks the confirmation completed;
8. commits once.

Its current effective lock order is:

`ai_request_reconciliation_confirmations(request_id) → ai_requests(request_id) → ai_usage(user_id, period)`

### 2.3 Deadlock cycle

For the same request, the following interleaving is possible:

| Transaction A — prepare | Transaction B — reconcile |
|---|---|
| Locks ai_requests row | |
| | Locks confirmation row |
| Waits for confirmation row | |
| | Waits for ai_requests row |

PostgreSQL may abort one transaction with a deadlock error. No live database was inspected and no deadlock was reproduced; this is a source-derived lock-cycle proof.

## 3. Minimal patch specification

### 3.1 Allowed source scope if separately approved

Only `commercial_storage.py::reconcile_ai_request()`:
- move the PostgreSQL `ai_requests ... FOR UPDATE` query before the PostgreSQL confirmation `... FOR UPDATE` query;
- keep the exact same selected columns and row predicates;
- keep the SQLite branch's `BEGIN IMMEDIATE` and reads semantically unchanged;
- retain all existing validation, rowcount checks, usage arithmetic, status updates and one final commit;
- do not introduce a second connection, nested transaction, new helper, schema change or network call.

Target PostgreSQL order:

1. `ai_requests WHERE request_id=? FOR UPDATE`
2. `ai_request_reconciliation_confirmations WHERE request_id=? FOR UPDATE`
3. `ai_usage WHERE user_id=? AND period=? FOR UPDATE`
4. existing conditional updates in the same transaction.

### 3.2 Why this order

- It matches the already-existing prepare path for the first two rows.
- It matches `_finish_ai_request()`'s request → usage order.
- It retains request identity as the root of reconciliation.
- It keeps usage as the last locked accounting row.
- It avoids changing business logic or the confirmation workflow.

### 3.3 Return and rollback behavior

Preserve current fail-closed semantics:
- missing request or confirmation → return False;
- wrong admin, non-processing confirmation, mismatched outcome/tokens/cost, or non-reserved request → return False;
- missing/insufficient usage reservation → return False;
- any failed conditional update/rowcount → return False;
- do not commit on any failed validation path;
- the connection close must leave the uncommitted transaction rolled back; explicit rollback behavior should be verified in the adapter/runtime tests, not assumed from this static document.

No partial update may survive a failed finalization.

## 4. Adjacent lock-order review

The inspected related functions establish these relevant orders:

| Function | Existing order | Assessment |
|---|---|---|
| `prepare_ai_request_reconciliation` | request → confirmation | Canonical first two rows |
| `reconcile_ai_request` | confirmation → request → usage | Inversion; proposed fix |
| `_finish_ai_request` | request → usage | Compatible with proposed order |
| `begin_ai_request` | PostgreSQL period advisory lock → aggregate reads / usage write → new request insert | Different reservation path; no same-request row-lock cycle established by this finding |
| `claim_ai_request_reconciliation` | conditional UPDATE of confirmation only | Does not subsequently acquire request row in this function |

This is a focused review, not proof that every AI-related SQL path has been exhaustively checked. Before implementation, search all reads/writes of `ai_requests`, `ai_request_reconciliation_confirmations` and `ai_usage` again on the exact target commit and confirm no other path introduces an inverse multi-row lock order.

## 5. Acceptance matrix

### 5.1 Functional regression

- AI-181-01: valid pending confirmation reconciles a reserved request as settled.
- AI-181-02: valid pending confirmation reconciles a reserved request as failed and releases the reservation.
- AI-181-03: missing request returns False without changing confirmation or usage.
- AI-181-04: missing confirmation returns False without changing request or usage.
- AI-181-05: wrong admin, outcome, tokens or amount returns False without partial changes.
- AI-181-06: request not in reserved state returns False without usage mutation.
- AI-181-07: insufficient/missing usage reservation returns False without marking confirmation completed.
- AI-181-08: repeated reconciliation cannot settle or release the same reservation twice.
- AI-181-09: failed conditional update rolls back all earlier writes.
- AI-181-10: existing SQLite behavior and return semantics remain unchanged.

### 5.2 PostgreSQL concurrency

- PG-181-01: prepare and reconcile run concurrently for the same request; both use request → confirmation order and complete or return a defined safe outcome without a deadlock cycle.
- PG-181-02: two reconciliation attempts for the same request; at most one finalizes the reservation.
- PG-181-03: reconciliation races with `_finish_ai_request()`; one terminal transition wins, usage is adjusted exactly once.
- PG-181-04: prepare races with `claim_ai_request_reconciliation()`; stale/pending/processing state predicates remain authoritative and no partial confirmation overwrite occurs.
- PG-181-05: unrelated requests for the same user/month preserve correct serialized usage accounting.
- PG-181-06: inject failure after each write and confirm full transaction rollback.

### 5.3 Evidence requirements

A real PostgreSQL test must capture:
- PostgreSQL major/minor version and isolation level;
- two independent connections and controlled interleaving;
- statement/lock order;
- transaction outcome and SQLSTATE where an error occurs;
- final request, confirmation and usage rows;
- proof that reservation is removed/charged at most once.

SQLite-only tests or fake repository tests do not close the PostgreSQL concurrency gate.

## 6. Implementation and approval boundary

The following remains unapproved:
- editing `commercial_storage.py`;
- adding or editing tests;
- running compile or tests;
- opening or modifying Neon/database branches;
- GitHub Actions;
- Telegram or AI provider calls;
- production, deployment, merge or PR workflow changes.

A separate owner approval is required for the exact source patch and test-authoring scope. A further explicit approval is required before any PostgreSQL/Neon test database use. Existing P0 test permission does not authorize these G181 changes.

## 7. Release impact

Until the PostgreSQL concurrency test passes:
- do not claim the AI reconciliation path is deadlock-safe on PostgreSQL;
- do not treat a SQLite pass as PostgreSQL evidence;
- keep uncertain AI requests in the existing review/reconciliation process;
- do not weaken the fail-closed behavior to avoid a deadlock error.

This issue is a targeted blocker for PostgreSQL AI reconciliation readiness. It does not by itself establish that ordinary AI request settlement is broken.

## 8. Explicit non-actions

Documentation only. No source or test file changed; no compile or tests run; no SQL executed; no Neon/database connection opened; no Telegram/AI API called; no production, GitHub Actions, deployment, merge or PR workflow changed.

**Conclusion:** G181 reduces G180-F01 to a one-function lock-order correction with a bounded acceptance matrix. The proposed order is request → confirmation → usage. Implementation remains gated by separate owner approval and real PostgreSQL concurrency evidence.
