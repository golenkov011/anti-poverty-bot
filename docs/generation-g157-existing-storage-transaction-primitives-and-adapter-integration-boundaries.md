# G157 — Existing storage transaction primitives and adapter integration boundaries

Date: 2026-12-23  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Scope: read-only static inspection of `storage.py`, `commercial_storage.py`, and `generation_repository.py`. Documentation only.

## 1. Existing backend primitives

### 1.1 Connection lifecycle in `storage.py`

- `get_db()` selects SQLite or PostgreSQL through `STORAGE_BACKEND`.
- PostgreSQL opens a `psycopg.connect(...)` connection with `dict_row`; SQLite opens a `sqlite3.connect(...)` connection with `sqlite3.Row`.
- The context manager yields the connection and closes it in `finally`.
- It does not expose a transaction/UoW object, does not commit on clean exit, and does not explicitly roll back on exception.
- Existing storage functions own their commits. A new TransactionManager must define explicit commit/rollback behavior rather than assume `get_db()` provides it.
- `_execute()` changes `?` placeholders to `%s` for PostgreSQL and otherwise delegates to `conn.execute`.

### 1.2 Existing payment lock pattern in `commercial_storage.py`

Static examples found in `create_payment_intent()` and `claim_payment_intent_for_checkout()`:

1. Insert the user's row into `payment_user_locks` with `ON CONFLICT(user_id) DO NOTHING`.
2. Select the same row; PostgreSQL appends `FOR UPDATE`.
3. Perform intent/checkout reads and writes while the connection remains open.
4. Commit before returning.

This is an existing payment serialization pattern. It is not yet a reusable Payment UoW capability, and it does not itself prove a new ExternalOperation adapter's transaction semantics.

### 1.3 Existing explicit transaction/locking patterns

Static examples in `commercial_storage.py` show:
- PostgreSQL row locks using `SELECT ... FOR UPDATE`.
- SQLite write serialization using `BEGIN IMMEDIATE` in selected workflows (including AI reservation/finalization paths).
- Explicit commits on successful terminal paths.
- Some early returns intentionally occur before commit; comments rely on connection close to roll back uncommitted changes.

These patterns are local to their functions. They are not a central transaction manager and do not establish uniform rollback behavior across the repository.

### 1.4 Generation repository status

`generation_repository.py` defines a `GenerationRepository.unit_of_work(write=...)` Protocol and a `GenerationUnitOfWork` surface. The reviewed file is a contract, not a concrete SQLite/PostgreSQL adapter. It provides a design precedent for repository-level UoW boundaries but cannot be instantiated as a backend.

## 2. Integration boundary for ExternalOperation P1

A correct P1 adapter must own one connection from entry to exit and expose capabilities bound to that connection.

Required rules:

1. Open exactly one backend connection per UoW.
2. Begin a write transaction with backend-appropriate semantics before lock-sensitive work.
3. For PAYMENT, acquire the existing per-user payment lock on that same connection before reading or mutating payment/operation state.
4. Execute payment repository operations and ExternalOperation operations on that same connection.
5. Append the ExternalOperation audit event in the same transaction as the state change.
6. Commit exactly once on clean exit; rollback on any exception or unsuccessful invariant.
7. Do not call existing high-level `commercial_storage` functions from inside the new UoW if those functions call `get_db()` themselves or commit independently. That would create a second connection/transaction and break atomicity.
8. Extract or implement connection-accepting lower-level operations only within a separately approved source-change scope.
9. Keep Telegram/provider calls outside the database transaction. Persist operation state before invocation and finalize/reconcile in a later transaction.
10. Keep readiness on a genuinely read-only connection/capability with no DDL/DML surface.

## 3. Backend-specific acceptance requirements

### SQLite

- Use an explicit write-locking strategy suitable for the supported SQLite version (including `BEGIN IMMEDIATE` where required).
- Verify that payment lock acquisition, operation claim/CAS, alias writes and audit append are serialized correctly.
- Verify rollback when any step fails before commit.
- Verify the adapter does not accidentally use a second connection through a helper.

### PostgreSQL

- Use row-level locking/CAS and exact affected-row checks.
- Verify lock ordering is stable across payment and operation rows.
- Verify uniqueness constraints arbitrate concurrent alias/operation creation.
- Verify audit append and state mutation roll back together.
- Verify read-only readiness does not acquire a write-capable transaction or mutate schema.

### Cross-backend parity

- Run identical contract scenarios against both real adapters.
- Include concurrent prepare/claim, stale fence, alias collision, audit failure, rollback, crash/restart and UNKNOWN reconciliation.
- Compare observable state and row counts, not only return values.

## 4. Important non-assumptions

- Existing `get_db()` is a connection factory, not a TransactionManager.
- Existing per-user payment locking is a pattern to reuse, not proof that ExternalOperation is already atomic with payment.
- Existing `FOR UPDATE` and `BEGIN IMMEDIATE` callsites are not a shared UoW implementation.
- Existing `GenerationRepository` is a Protocol, not a concrete adapter.
- No new ExternalOperation tables, indexes, migrations, adapter classes, or readiness queries were created or inspected in a live database during this review.

## 5. Status and next gate

- Existing SQLite/PostgreSQL connection primitives: present.
- Existing payment per-user lock pattern: present.
- Shared TransactionManager implementation for ExternalOperation: not present in the reviewed files.
- Concrete ExternalOperation SQLite/PostgreSQL adapters: not present.
- Atomic Payment + ExternalOperation UoW: not established.
- Real database verification: not performed.

Next safe design step: prepare the exact P1 adapter and transaction implementation packet, mapping each required operation to connection-level SQL, lock order, CAS predicates, constraints, and rollback tests. Implementation still requires separate approval for source files, schema/migrations and test execution.
