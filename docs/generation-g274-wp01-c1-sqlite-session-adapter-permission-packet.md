# G274 — WP01-C1 SQLite Transaction Session Adapter: Exact Permission Packet

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: owner permission request; documentation-only; no implementation performed.

## 1. Decision requested

Approve or reject one narrow source-only package:

**WP01-C1: implement the SQLite connection/transaction session adapter for the backend-neutral WP01-B1 manager.**

Recommended decision: APPROVE WP01-C1 exactly as scoped below, subject to the constraints in this packet.

This package implements only connection ownership, transaction begin/commit/rollback/close and per-connection SQLite safety settings. It does not implement domain repositories or persistent capabilities, and by itself does not make the bot use the new transaction manager.

## 2. Current baseline

The following files were fetched from the working branch after WP01-B1:

| File | Current blob SHA | Role |
|---|---|---|
| `transaction_manager.py` | `3eac899ac1f0e13f55b5da2c40f6efed86cbd608` | Backend-neutral `DefaultTransactionManager` |
| `transaction_uow.py` | `2e25c4a1aaa11def71d05e7a495d00e92ca548e1` | Backend-session Protocol and purpose-bound capability contracts |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | Existing legacy connection context and independent commits |

Before any authorized edit, re-fetch the baseline files and confirm no unexpected changes. If a relevant fingerprint changed, stop and return with a revised packet.

## 3. Exact file in scope

1. New file only: `sqlite_transaction_session.py`

No existing file may be edited in WP01-C1.

## 4. Proposed adapter contract

Implement a concrete SQLite session/factory that satisfies the existing `TransactionBackendSession` / `TransactionBackendSessionFactory` Protocols.

The adapter must receive its connection factory and capability builder by dependency injection. It must not:
- read `DATABASE_URL`, `STORAGE_BACKEND` or any environment variable;
- choose or modify the production database path;
- import or call `storage.get_db()` or legacy storage helpers;
- expose a raw connection to handlers or the transaction manager;
- create schema, run DDL, migrations, indexes or backfills;
- implement domain SQL repositories or invent missing schema.

The SQLite session may hold its private connection internally and pass it only to its injected, trusted capability builder. The builder returns the already-defined payment capability set or read-only readiness capability. Actual capability implementations and their SQL are outside WP01-C1.

## 5. Required SQLite transaction behavior

### Connection and begin

- Exactly one newly opened, idle SQLite connection per session.
- Reject a connection that is already inside a transaction.
- Enable foreign-key enforcement on every connection before beginning a transaction; read back and verify `PRAGMA foreign_keys = 1`.
- For write UoWs, use an explicit `BEGIN IMMEDIATE` to acquire the SQLite writer reservation at transaction start.
- For READINESS, enable `PRAGMA query_only = ON`, verify it, and begin an explicit read transaction.
- If begin/setup fails, clean up any partially opened transaction before raising, so the backend contract is upheld: a failed `begin()` leaves no active transaction.
- Do not silently downgrade write locking or read-only enforcement.

### Commit, rollback and close

- Commit exactly once.
- Rollback at most once when requested by the manager.
- Do not retry a failed commit or infer whether it committed.
- Close the private connection exactly once on session close.
- Reject invalid lifecycle order (double begin, commit/rollback without an active transaction, use after close).
- Preserve the original failure if cleanup also fails, attaching cleanup information without exposing SQL or credentials.

### Capability retrieval

- Return only `PaymentCapabilitySet` for the four existing payment write purposes.
- Return only `ReadinessQueryCapability` for READINESS.
- Do not provide AI, reminder, product/task, G34 lifecycle or general-purpose connection capabilities.
- Do not claim that durable fence or ExternalOperation persistence exists until separate repositories/schema are implemented.

## 6. Explicitly excluded work

Not authorized:
- edits to `transaction_manager.py`, `transaction_uow.py`, `storage.py`, `commercial_storage.py`, `main.py`, handlers or workers;
- SQLite payment/fence/ExternalOperation repository implementations;
- any schema, DDL, migration, indexes, backfill or schema version;
- PostgreSQL adapter or repositories;
- tests or test fixtures;
- compile, lint, test execution or runtime startup;
- database/Neon access;
- GitHub Actions;
- Telegram/provider calls;
- production configuration, restart or deployment;
- merge or PR workflow changes.

## 7. Static acceptance criteria

- Only `sqlite_transaction_session.py` is created.
- Adapter implements the existing backend session Protocol without changing its public shape.
- One injected connection per session; no hidden second connection.
- Foreign keys are enabled and verified before transaction start.
- Write transaction uses explicit `BEGIN IMMEDIATE`.
- Readiness uses query-only mode and cannot perform writes through the session.
- Failed begin leaves no active transaction.
- Commit/rollback/close lifecycle rejects invalid repeated operations.
- No environment lookup, legacy storage call, SQL repository, DDL, migration or runtime wiring.
- No secrets or connection strings appear in errors/logging.
- Static review is not executable verification; tests and compile remain separate approvals.

## 8. Dependencies and blockers

1. WP01-B1 orchestration source is implemented, but no concrete backend session exists yet.
2. WP01-C1 does not implement the capability builder's domain repositories. It is an adapter seam only.
3. Durable `UserAuthorizationFence` and `ExternalOperation` persistence remain separate work and require schema/retention decisions.
4. D-01/D-02/D-08/D-09 and O-113 legal/retention decisions remain open; this packet therefore forbids schema and migration work.
5. G34-O1..O5 remain unapproved; no lifecycle capability is included.
6. Global lock order and two-session concurrency behavior remain unproven.
7. Test authoring, compile and execution are not requested here.

## 9. Separate approvals still required

After WP01-C1, separate exact owner decisions will still be needed for:
- SQLite domain repositories and schema;
- isolated SQLite test authoring and execution;
- compile/lint;
- durable fence provisioning/backfill;
- ExternalOperation tables, aliases, audit and repository;
- PostgreSQL adapter/repositories and isolated Neon verification;
- runtime composition and caller migration;
- production, deployment, Actions or provider operations.

## 10. Non-actions

Creating G274 is documentation-only. No source/test files were changed or authored; no compile/tests were run; no database/Neon, Telegram/provider, Actions, production, deployment, merge or PR workflow operation was performed.

**Owner response required:** approve or reject WP01-C1 exactly as specified. A general “continue” is not treated as source, test, compile, schema, database or runtime permission.
