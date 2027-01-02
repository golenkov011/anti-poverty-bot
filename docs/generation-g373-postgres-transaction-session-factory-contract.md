# G373 — PostgreSQL transaction session/factory implementation contract

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: 3adf042438c7fefdfdd335dd2fcbd396f6a0083b
Type: source-derived interface and verification contract; design only.

## 1. Purpose and status

G372-A design decisions O372A-01..08 have been approved and recorded in `docs/generation-g372a-owner-approval-record.md`.

This document defines the first implementation boundary in the G371 sequence: a PostgreSQL backend session and session factory that can eventually be injected into the existing backend-neutral `DefaultTransactionManager`.

**No PostgreSQL session/factory code is implemented by this generation.** G372-A explicitly reserves session/factory implementation for a separate approval. This contract makes that later approval concrete and reviewable.

No USER_DATA capability builder or domain adapter is included here. The factory/session foundation must remain useful without exposing a partial USER_DATA capability set.

## 2. Existing contracts that must not be changed

### 2.1 Backend-neutral session contract

`transaction_uow.py` already defines:
- `TransactionBackendSession`;
- `TransactionBackendSessionFactory`;
- `TransactionManager`;
- the exact ten-member `UserDataCapabilitySet`;
- `TransactionPurpose.USER_DATA`;
- strict request validation and the purpose-bound capability protocols.

The PostgreSQL implementation must satisfy the existing `TransactionBackendSession` protocol without changing the protocol to expose a connection or add PostgreSQL-specific types.

The existing `DefaultTransactionManager` owns orchestration:
- requests a fresh session from the injected factory;
- validates purpose/write mode before opening a session;
- begins once;
- asks the session for the purpose-specific capability surface;
- commits once on successful body exit;
- rolls back at most once after successful begin when the body/build path fails;
- closes the session in all paths;
- does not retry a failed commit because its outcome may be unknown.

Do not duplicate this orchestration in a PostgreSQL manager. Inject a PostgreSQL session factory into the existing manager.

### 2.2 SQLite reference implementation

`sqlite_transaction_session.py` is the behavioral reference for:
- one private connection per session;
- injected connection factory and capability builder;
- no environment lookup or application database-path selection;
- one begin attempt and one capability-build attempt;
- transaction-mode enforcement;
- one commit/rollback/close lifecycle;
- fail-safe cleanup and preservation of the primary exception.

Do not copy SQLite PRAGMA or `BEGIN IMMEDIATE` behavior into PostgreSQL. PostgreSQL has different transaction and locking semantics.

## 3. Proposed module boundary

Recommended new module names:
- `postgres_transaction_session.py`: private psycopg connection lifecycle and session implementation.
- `postgres_transaction_composition.py`: typed connection-factory and capability-builder composition, added only when a concrete PostgreSQL capability builder is authorized and available.

For the first session/factory slice, keep the module narrow:
- a `PostgresTransactionSession` implementing `TransactionBackendSession`;
- a `PostgresTransactionSessionFactory` implementing `TransactionBackendSessionFactory`;
- injected `ConnectionFactory` and `CapabilityBuilder` callables;
- no import from `commercial_storage`, `storage`, `bot` or environment configuration;
- no automatic schema creation, migration, bootstrap, readiness query or data access in factory construction.

The factory must not silently call `psycopg.connect(DATABASE_URL)`. The trusted application composition root supplies a connection factory only after a separately approved integration boundary. No credentials or URLs are stored in this module.

## 4. Connection and transaction contract

### 4.1 Connection creation

- One factory invocation creates one fresh psycopg 3 connection.
- A connection already in a transaction is rejected and closed by the factory.
- The connection must be private to the returned session; no public property or capability exposes it.
- Driver import is local or injected so importing the application does not create a database connection.
- Use the installed psycopg 3 dependency already declared in `requirements.txt`; do not add another driver.
- Set a single mapping row factory (`dict_row`) at connection creation, consistent with the approved G372-A row-mapping direction. PostgreSQL adapters must use named-column access only; no `row[0]` positional reads.
- The factory must not execute SQL, inspect schema, alter session settings or perform readiness checks.

### 4.2 Explicit transaction start

Use psycopg connection transaction status to prove the connection is idle before begin. Do not issue a preliminary SQL query that implicitly opens a transaction.

Recommended lifecycle:
- connect in autocommit mode so connection setup remains outside an implicit transaction;
- for read-only mode execute the fixed internal statement `BEGIN READ ONLY`;
- for write mode execute the fixed internal statement `BEGIN`;
- verify transaction status is INTRANS after successful begin;
- never interpolate user input into transaction-control SQL.

The session must reject:
- a second begin attempt;
- a non-bool `read_only` argument;
- begin when the connection is not idle;
- capability access before begin or after transaction completion;
- capability access inconsistent with read/write mode;
- more than one capability build in a session.

The existing `USER_DATA` purpose is write-only. Its session method must eventually return exactly one complete `UserDataCapabilitySet`; partial or placeholder capabilities are forbidden.

### 4.3 Commit, rollback and close

- Commit is attempted exactly once.
- A commit exception is reported as an unknown outcome; never retry commit or infer rollback success.
- Rollback is attempted at most once, only after a successful begin and while the transaction is active.
- A rollback failure must not mask the original body/build failure; attach only safe exception-type metadata.
- Close is attempted exactly once, including begin/build/commit failure paths.
- Do not expose SQL, DSN, credentials or provider error messages in normalized domain errors.
- No transaction retry loop belongs in the session. A future adapter may retry a database-only transaction only under a separately reviewed SQLSTATE/idempotency contract, never replay an external side effect.

## 5. Error taxonomy

Use a narrow normalized error boundary:
- configuration/factory contract errors: stable `TypeError`/`ValueError` or a dedicated safe configuration error;
- transaction lifecycle misuse: stable `RuntimeError` or a dedicated transaction-state error;
- driver/connect/query failures: normalized storage error without DSN, SQL text or raw provider message;
- commit failure: distinct unknown-outcome signal, not a generic retryable failure;
- close/rollback secondary failure: preserve primary error and add a safe note containing only the secondary exception type.

Do not broadly catch `BaseException` and silently convert process-control exceptions. Cleanup may catch `BaseException` only to preserve the primary failure and re-raise it unchanged.

## 6. Capability-builder boundary

The session factory receives a builder callable, but G373 must not implement USER_DATA adapters.

For an eventual USER_DATA build:
- builder receives the one private connection and `TransactionPurpose.USER_DATA`;
- it must bind all ten capabilities to that exact connection and transaction;
- it must not open another connection or commit/rollback;
- session verifies the result is `UserDataCapabilitySet`;
- `DefaultTransactionManager` performs structural protocol checks for all ten members;
- builder failure leaves transaction rollback and close to the manager/session lifecycle;
- no SQLite capability may be reused against psycopg.

Until all ten PostgreSQL adapters exist, the PostgreSQL builder must fail closed for USER_DATA. Do not return a partial set, route to SQLite, or fall back to legacy `commercial_storage` functions.

For this session/factory-only slice, a temporary builder can be test-only and must not be wired into application runtime.

## 7. Required test contract before implementation can be accepted

Tests must use a fake psycopg connection/driver boundary for deterministic unit coverage, plus isolated PostgreSQL integration tests only after a target is explicitly named and approved.

### Factory tests
1. Reject non-callable connection factory and capability builder.
2. Create exactly one fresh connection/session per invocation.
3. Reject non-psycopg connection objects.
4. Reject and close a connection that is already in a transaction.
5. Do not execute SQL or perform schema inspection during factory creation.
6. Confirm configured row factory is named/dict style.

### Begin/lifecycle tests
7. Reject invalid `read_only` values and repeated begin.
8. Reject begin when transaction status is not IDLE.
9. Begin read-only with exactly the fixed `BEGIN READ ONLY` command.
10. Begin write with exactly the fixed `BEGIN` command.
11. Verify successful begin produces INTRANS status.
12. Reject capability access before begin and after commit/rollback.
13. Reject write capability access in read-only mode.
14. Reject read-only readiness capability access in write mode.
15. Enforce one capability build per session.
16. Commit exactly once on success.
17. Do not retry a failed commit; report unknown outcome.
18. Roll back at most once after body/build failure.
19. Preserve primary error if rollback or close also fails.
20. Close exactly once in all terminal paths.

### Security/contract tests
21. No raw connection attribute/property on public session interface.
22. No environment variable or DSN lookup in the module.
23. No SQL/migration/readiness/data query during factory construction.
24. No SQLite adapter or legacy storage fallback.
25. USER_DATA result must be the exact complete `UserDataCapabilitySet`; wrong or partial type fails closed.

### Integration tests (later, separately gated)
26. Verify read-only transaction rejects INSERT/UPDATE/DDL at PostgreSQL server level.
27. Verify write transaction commits and rolls back on an isolated disposable database.
28. Verify independent sessions own independent connections.
29. Verify no connection reuse after close.
30. Verify transaction status is idle after successful commit/rollback and connection is closed.

No live or isolated database test is authorized by this design packet.

## 8. Implementation review checklist

- [ ] Existing backend-neutral protocols unchanged.
- [ ] SQLite implementation and behavior unchanged.
- [ ] No changes to `STORAGE_BACKEND`, `DATABASE_URL` or production composition.
- [ ] No DDL, migration runner, schema bootstrap or readiness query.
- [ ] No USER_DATA capability adapters in this slice.
- [ ] Connection injected; no implicit global connection creation.
- [ ] Named row mapping used consistently.
- [ ] Begin/commit/rollback/close invariants tested.
- [ ] Unknown commit outcome is never retried.
- [ ] No tests described as passing unless actually run.

## 9. Explicit next approval gate

The owner may separately authorize implementation of the source-only PostgreSQL session/factory against this contract, with:
- new module and focused unit tests only;
- no application runtime wiring;
- no USER_DATA adapter implementation;
- no SQL/DDL/migration or schema/readiness access;
- no Neon/Infrlo/production connection;
- no Actions, merge, PR or deployment.

A separate later approval is required for application composition, PostgreSQL schema/migration work, each adapter implementation slice and any isolated test database access.

## 10. Verification and non-actions

- Static repository source inspection only.
- No source code or tests changed.
- No test suite, compile or Actions run.
- No psycopg connection opened.
- No database/Neon/Infrlo access.
- No SQL executed, DDL authored or migration applied.
- No production configuration, merge, PR or deployment changed.
