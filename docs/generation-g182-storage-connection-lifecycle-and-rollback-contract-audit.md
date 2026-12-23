# G182 — Storage Connection Lifecycle and Rollback Contract Audit

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-23  
**Scope:** inspect the shared connection helper and representative payment/AI transaction functions for connection ownership, commit/rollback behavior and implications for the future TransactionManager. No database or runtime was accessed.

## 1. Executive result

The current `get_db()` helper is a connection-lifecycle wrapper, not a transaction manager:
- it opens a SQLite or PostgreSQL connection;
- yields the connection;
- closes it in `finally`;
- it does not commit on successful exit;
- it does not explicitly roll back on exceptional or early-return exit;
- individual storage functions own their commit points.

The source contains many early returns after transaction work has begun. These paths intentionally do not call commit. The current safety assumption is that closing the connection discards any uncommitted transaction. That is normal behavior for the underlying drivers, but the repository does not make the rollback contract explicit in a shared application abstraction or verify it with a cross-backend acceptance test.

This does not establish a data leak or a committed partial write. It identifies an implicit transaction-lifecycle dependency that should be made explicit before the new shared TransactionManager and multi-repository UoW are introduced.

## 2. Source snapshot

| File | Blob SHA | Relevant area |
|---|---|---|
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | `get_db()`, connection creation/close |
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | payment/AI commits, conditional returns |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` | P0 purpose/capability Protocols |

## 3. Exact current connection behavior

### 3.1 PostgreSQL branch

`storage.py::get_db()`:
1. reads `DATABASE_URL`;
2. imports psycopg and dict_row;
3. calls `psycopg.connect(database_url, row_factory=dict_row)`;
4. yields the connection;
5. translates `psycopg.Error` raised inside the context to `StorageError`;
6. closes the connection in `finally`.

There is no explicit `conn.commit()` or `conn.rollback()` in the helper. Connection transaction configuration is not explicitly overridden in the inspected call.

### 3.2 SQLite branch

`get_db()`:
1. reads `SQLITE_DB_PATH` or `DB_PATH`;
2. calls `sqlite3.connect(sqlite_path)`;
3. sets `sqlite3.Row`;
4. yields the connection;
5. closes it in `finally`.

There is no explicit `conn.commit()` or `conn.rollback()` in the helper. The default SQLite connection transaction behavior is used; no explicit isolation-level policy is set in this helper.

### 3.3 Implications

The helper deliberately leaves transaction ownership to the caller. A future adapter must not treat entering/exiting `get_db()` as an atomic unit of work. It must own begin, commit, rollback, error translation and connection closure as one explicit lifecycle.

The current helper also does not centralize:
- lock timeout/deadlock classification;
- retryability classification;
- transaction purpose/capability validation;
- instrumentation of transaction duration;
- deterministic rollback verification.

## 4. Representative current transaction patterns

### 4.1 AI request reconciliation

`prepare_ai_request_reconciliation()`:
- obtains the request row lock on PostgreSQL or begins SQLite `BEGIN IMMEDIATE`;
- reads/upserts confirmation;
- commits only after a successful rowcount check;
- returns early on missing/stale/completed state or failed rowcount without an explicit rollback call.

`reconcile_ai_request()`:
- locks confirmation/request/usage on PostgreSQL or begins `BEGIN IMMEDIATE` on SQLite;
- validates exact admin, status, outcome, tokens, cost and reservation;
- performs conditional usage/request/confirmation updates;
- commits only after all rowcounts match;
- returns False on failed validation/rowcount without an explicit rollback call.

`_finish_ai_request()`:
- locks request or begins `BEGIN IMMEDIATE`;
- adjusts usage then request;
- commits only when both rowcounts are exactly one;
- returns False on failure without an explicit rollback call.

These functions are designed to avoid committing partial state. Their early-return correctness depends on the uncommitted transaction being discarded when the connection closes.

### 4.2 Payment transaction patterns

The payment storage layer similarly owns its commits within individual functions. Payment locks and conditional writes are grouped under one connection, but `get_db()` itself does not provide a shared UoW or a common rollback API.

Some payment functions explicitly call `conn.rollback()` in narrow exception paths, while many ordinary failure returns rely on connection closure. The existence of isolated explicit rollbacks does not create a consistent transaction lifecycle contract across the module.

### 4.3 Diagnostic storage

The SQLite legacy money-schema rebuild explicitly calls `BEGIN IMMEDIATE`, commits on success and rolls back on exception. This is a more explicit local pattern, but it is not generalized into the shared connection helper or a reusable UoW.

## 5. Findings

| ID | Finding | Severity | Required closure |
|---|---|---|---|
| G182-F01 | `get_db()` closes connections but does not define an explicit transaction outcome contract. | HIGH for new UoW integration | Add a dedicated TransactionManager with explicit begin/commit/rollback/close semantics |
| G182-F02 | Many early-return failure paths rely on driver connection-close rollback. | MEDIUM | Add SQLite/PostgreSQL tests proving no partial state survives each early return |
| G182-F03 | PostgreSQL and SQLite connection setup do not expose one explicit, reviewed transaction configuration contract. | MEDIUM | Define backend-specific begin/isolation/timeout behavior in adapters |
| G182-F04 | Error translation is uneven: PostgreSQL driver errors are wrapped by `get_db()`, while SQLite errors are not normalized there. | MEDIUM | Define stable storage error taxonomy and preserve SQLSTATE/driver cause internally |
| G182-F05 | Existing storage functions own commits independently, so calling them from a future composed UoW could commit outside the caller's transaction. | HIGH | Use connection-accepting low-level repository methods inside composed UoWs; prohibit nested high-level committing wrappers |
| G182-F06 | Transaction duration, lock wait and rollback evidence are not captured by a common transaction boundary. | MEDIUM | Add non-sensitive transaction diagnostics in the future adapter, subject to O-113 retention policy |

## 6. Required future TransactionManager contract

The P1 adapter should make the following lifecycle explicit:

1. Acquire exactly one backend connection.
2. Begin a transaction with an explicit backend-specific policy.
3. Construct only the capabilities allowed by the selected `TransactionPurpose`.
4. Yield the caller-owned UoW and repositories.
5. On normal exit, commit exactly once.
6. If the body raises, a capability fails, a rowcount invariant fails or commit fails, roll back where the connection remains usable.
7. Close the connection exactly once.
8. Preserve the primary exception; attach rollback/close errors without masking it.
9. Never silently commit on a failure/early-return signal.
10. Never permit a repository method to open a second connection or commit independently when operating inside the composed UoW.

A normal return value of False must not be interpreted generically as a rollback signal unless the UoW contract explicitly defines it. Prefer an exception or an explicit abort result for transaction-fatal invariant failures so a caller cannot accidentally commit after a failed repository operation.

## 7. Acceptance matrix

### 7.1 Backend lifecycle

- TX-182-01: clean UoW commits once and closes once.
- TX-182-02: exception in body rolls back once and closes once.
- TX-182-03: explicit abort/failed invariant rolls back and cannot be committed by caller.
- TX-182-04: commit failure triggers rollback when possible and always closes.
- TX-182-05: rollback failure does not mask the original operation exception.
- TX-182-06: connection acquisition failure creates no UoW and no cleanup call on a missing connection.
- TX-182-07: connection close failure is surfaced/recorded without reporting success.
- TX-182-08: nested UoW creation is rejected for a connection already owned by a caller.

### 7.2 Existing-function early-return rollback

For each case, run in a disposable isolated backend, take before/after row snapshots and prove no partial write:
- TX-182-09: missing request in AI finalizer;
- TX-182-10: wrong admin or mismatched confirmation;
- TX-182-11: missing/insufficient AI usage aggregate;
- TX-182-12: first conditional update succeeds but later request update fails;
- TX-182-13: request update succeeds but confirmation finalization fails;
- TX-182-14: payment event finalizer fails after evidence validation;
- TX-182-15: refund saga local finalization fails after operation evidence is available.

### 7.3 Dialect and error parity

- TX-182-16: SQLite and PostgreSQL have the same logical commit/rollback outcomes.
- TX-182-17: PostgreSQL deadlock/serialization/connection errors are classified without unsafe automatic replay.
- TX-182-18: SQLite busy/locked errors are classified without retrying an external side effect.
- TX-182-19: all transaction purposes expose only their approved repository capabilities.
- TX-182-20: no network call occurs while a database transaction is open.

## 8. Implementation boundaries

This audit authorizes no source changes. The following still require separate explicit approval:
- TransactionManager and adapter implementation;
- migration/schema work;
- tests or test fixture edits;
- compile or test execution;
- any Neon/database use;
- GitHub Actions;
- Telegram/AI provider calls;
- production, deployment, merge or PR workflow changes.

Existing P0 source/test approvals do not authorize P1 transaction adapter work. The P1 architecture must also remain aligned with G148 Option A, O150-01..08 and the open G34/O-113/D-01..D-10 decisions.

## 9. Explicit non-actions

Documentation only. No source/tests changed; no compile/tests run; no SQL executed; no database or Neon branch accessed; no API called; no production, GitHub Actions, deployment, merge or PR workflow changed.

**Conclusion:** G182 confirms that the current connection helper is not a transaction manager and that some failure paths rely on implicit rollback-on-close behavior. The future P1 adapters need an explicit, testable transaction lifecycle before repositories are composed across payment, ExternalOperation and lifecycle contexts.
