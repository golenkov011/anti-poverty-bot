# G275 — WP01-C1 SQLite Session Adapter Static Integration Review

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only static review and narrow corrective permission packet.

## 1. Reviewed baseline

The following files were fetched from the named branch for this review:

| File | Blob SHA |
|---|---|
| sqlite_transaction_session.py | f36db04e4a4463734eb79917cca5f855b3f57406 |
| transaction_manager.py | 3eac899ac1f0e13f55b5da2c40f6efed86cbd608 |
| transaction_uow.py | 2e25c4a1aaa11def71d05e7a495d00e92ca548e1 |
| G274 permission packet | 7e455a4c76eb954879f1280cf3a9ff71ee079972 |

This is source readback and static reasoning only. No tests, compile, runtime, database, Actions, Telegram/provider or production operation was performed.

## 2. Integration contract confirmed

The adapter and manager currently align on the main path:
- the manager obtains one backend session and calls begin once;
- a successful begin is followed by capability construction, one commit on clean exit, and close;
- an exception after successful begin triggers at most one rollback, then close;
- payment capabilities are restricted to PREPARE, CLAIM, FINALIZE and RECONCILE;
- READINESS receives a read-only capability and uses query_only mode;
- the adapter does not expose a public raw-connection accessor and does not select an application database path.

These are static observations, not proof of executable behavior or concurrency safety.

## 3. Corrective finding: failed-begin cleanup ownership

A narrow lifecycle mismatch exists on one exceptional path.

In sqlite_transaction_session.py, SQLiteTransactionSession.begin() catches a setup exception. If a partial transaction exists and connection.rollback() itself fails, the adapter:
1. marks the session closed;
2. marks close as already attempted;
3. calls connection.close() itself;
4. re-raises the original begin exception.

In transaction_manager.py, _unit_of_work() assumes the backend contract that a failed begin leaves no active transaction and that the manager owns session.close() in its finally block. Therefore, after the adapter's rollback-failure path has already closed the connection, the manager calls session.close() again. The adapter rejects that second session close with RuntimeError; the manager records it as a secondary cleanup error.

The physical connection close is attempted only once, but session-close ownership is split between adapter and manager and the documented single-owner lifecycle is not cleanly satisfied. The safest narrow correction is to leave final connection closure to the manager on this path: the adapter should preserve the rollback failure as a note on the primary begin exception, not self-close the session. The manager's finally block then performs the one close attempt.

This correction must preserve the original begin exception, avoid retrying rollback, and never leak the connection.

## 4. Exact requested source permission: WP01-C1-R1

Approve a narrowly scoped correction to the existing file:
- modify only sqlite_transaction_session.py;
- remove adapter-owned connection close from the begin-failure rollback-failure branch;
- retain safe cleanup-note behavior and preserve the original begin exception;
- ensure the manager remains the sole owner of the final close attempt;
- do not change transaction_manager.py, transaction_uow.py, any repository, handler, worker or runtime composition.

No other source changes are included.

## 5. Explicit exclusions

This request does not authorize:
- tests or test fixtures to be authored or changed;
- test execution, compile, lint or runtime execution;
- SQLite/PostgreSQL repositories, schema, DDL, migrations or backfill;
- database/Neon access or creation of database objects;
- GitHub Actions;
- Telegram/provider calls;
- runtime wiring, production configuration, restart or deployment;
- merge, retarget, close or other PR workflow changes.

Those remain separate approvals. The current WP01-C1 adapter has not been executable-verified.

## 6. Next gates after this correction

After any separately approved correction, the next safe technical gate is isolated SQLite test authoring for transaction lifecycle and failure injection. Test authoring and test execution should be approved separately. Durable UserAuthorizationFence and ExternalOperation repositories/schema remain blocked by unresolved schema, legal/retention and lock-order decisions; no migration should be started from this packet.

## 7. Owner response required

Please approve or reject **WP01-C1-R1 exactly as described in section 4**. A general “continue” is not treated as source, test, compile, schema, database or runtime permission.
