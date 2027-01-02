# G299 — WP-A2 SQLite persistence and same-session composition feasibility

Date: 2026-12-24  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Review type: documentation/static source analysis only.

## 1. Result

The existing transaction foundation is reusable, but **WP-A2 cannot be completed as a schema-neutral adapter task** on the current source baseline.

The branch contains:
- a backend-neutral `DefaultTransactionManager`;
- a SQLite session lifecycle adapter that accepts an injected connection factory and capability builder;
- payment/fence/ExternalOperation capability Protocols;
- ExternalOperation domain models and repository Protocols.

The branch does **not** contain:
- a concrete SQLite ExternalOperation repository/UoW;
- a concrete SQLite AuthorizationFence repository/capability;
- a concrete payment capability builder;
- a composition root that constructs those capabilities from one physical connection;
- DDL for the ExternalOperation persistence model or UserAuthorizationFence in the inspected `storage.py` and `commercial_storage.py` schema initialization paths.

The Protocols require durable operation, alias, audit, notification, lease/fencing and authorization-fence behavior. Those records cannot be persisted without a defined schema. Adding a repository without DDL would only create an in-memory/fake or nonfunctional adapter, not production persistence.

**Conclusion:** first approve and complete a schema-design-only gate. Do not write an adapter, change startup wiring, or touch a database until the schema contract and separate implementation permissions exist.

## 2. Source fingerprints inspected

| File | Current blob SHA |
|---|---|
| `transaction_manager.py` | `3eac899ac1f0e13f55bda2c40f6efed86cbd608` |
| `sqlite_transaction_session.py` | `356e84320c5a4256ce08023ee4183aed82ed3e31` |
| `transaction_uow.py` | `eba13fe6c23536c163c6b1fdeb4efa266df6a330` |
| `external_operation_repository.py` | `31341316a8b609f90304b8034ef9c4d74caeb3bd` |
| `external_operation.py` | `d7afd92a65e29467398a275a87151cdcceb94f18` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |

## 3. Existing transaction foundation

### 3.1 Manager

`DefaultTransactionManager` obtains one backend session from its injected session factory, begins one transaction, builds one purpose-bound UoW, yields it, commits once on clean exit, attempts rollback at most once after a successful begin when the body fails, and closes the session in cleanup.

The manager deliberately knows nothing about SQL, paths, environment variables, domain repositories or provider calls. This separation is sound and should be preserved.

### 3.2 SQLite session

`SQLiteTransactionSessionFactory` receives:
- a `ConnectionFactory` returning a fresh `sqlite3.Connection`;
- a `CapabilityBuilder` receiving that same connection and a `TransactionPurpose`.

The session:
- rejects a non-idle connection;
- enables and verifies foreign keys;
- uses `BEGIN IMMEDIATE` for write purposes;
- uses `PRAGMA query_only=ON` plus `BEGIN` for READINESS;
- builds capabilities once;
- keeps the raw connection private;
- commits, rolls back and closes through the session lifecycle.

This provides the correct seam for a same-connection composition, but it does not supply the connection factory or any domain capability implementation.

### 3.3 Payment composition contract

The current payment capability set requires three sibling capabilities built from the same session:
- `AuthorizationFenceCapability`;
- `PaymentTransactionCapability`;
- `PaymentExternalOperationCapability`.

The payment UoW is a single composed object exposing these capabilities. P belongs only to `PaymentTransactionCapability`; the ExternalOperation capability must not acquire it.

A future builder must construct all three over the exact same `sqlite3.Connection`. Constructing separate repositories that each call `get_db()` would violate this requirement even if they point to the same database file.

## 4. Legacy storage is not a reusable transaction factory

Current `storage.get_db()`:
- chooses SQLite/PostgreSQL through `STORAGE_BACKEND`;
- for SQLite, resolves `SQLITE_DB_PATH` or `DB_PATH`;
- opens a new connection;
- sets `row_factory = sqlite3.Row`;
- yields it and closes it in its own `finally` block.

The default `DB_PATH` is the relative path `users_data.db`.

This context manager cannot itself serve as the session factory: it owns a context-managed connection lifetime, while `SQLiteTransactionSessionFactory` needs a fresh raw connection whose lifecycle is owned by `DefaultTransactionManager`.

A separate connection opened by any legacy storage function during a managed UoW would also break atomicity. For example, a payment row written through legacy `get_db()` and an ExternalOperation marker written through the managed session would commit independently. Same database path is not the same transaction.

The current `_execute` helper also chooses placeholder syntax from the global `STORAGE_BACKEND` environment setting. A SQLite composition must not be allowed to run while the helper believes the backend is PostgreSQL. Backend selection must be explicit and consistent at composition construction; do not infer it from `DATABASE_URL` alone.

## 5. Missing durable schema is a hard blocker

The inspected schema creation/migration paths in `storage.py` and `commercial_storage.py` contain no references to:
- ExternalOperation records;
- versioned identity aliases;
- ExternalOperation audit events;
- ExternalOperation lease/fencing state;
- ExternalOperation notification/outbox records;
- UserAuthorizationFence records and monotonic versions.

The ExternalOperation repository Protocol requires atomic behavior for:
- insert-if-absent with identity alias uniqueness;
- immutable fingerprint conflict handling;
- alias registration;
- lease claim and fencing version;
- exact state transitions;
- expired CLAIMED release only with proof;
- RUNNING expiry to UNKNOWN;
- evidence-backed UNKNOWN reconciliation;
- append-only audit;
- unique notification enqueue;
- bounded due/unresolved scans.

The authorization-fence capability additionally requires durable per-user lock/snapshot/transition semantics. No concrete table or constraint definition for those behaviors is present in the inspected storage DDL.

No exact table layout is prescribed by this audit. Table names, field types, indexes, uniqueness, foreign keys, retention and migration strategy require a separate schema design. Do not reverse-engineer or invent them in the adapter.

## 6. Safe WP-A2 dependency sequence

### A2-Schema — design only

Prepare a schema contract, without applying it:
1. Map every required Protocol method to durable rows and exact atomicity/uniqueness constraints.
2. Define ExternalOperation identity and alias uniqueness, fingerprint immutability, lease/fencing fields and state-transition CAS.
3. Define append-only audit and notification/outbox identity/uniqueness.
4. Define UserAuthorizationFence creation, monotonic version, blocked state and missing-row fail-closed behavior.
5. Define indexes and query plans for bounded due/unresolved scans.
6. Define SQLite type/constraint semantics and confirm they do not silently diverge from the approved Postgres contract.
7. Identify whether existing `init_commercial_db()` migration behavior must be separated from application startup; no automatic DDL at runtime should be assumed.
8. Define rollback/backup and migration evidence requirements without running them.

This stage needs a separate owner approval for schema design/documentation. It does not authorize DDL code, migration files, database access or Neon operations.

### A2-Adapter — implementation only after schema approval

A later bounded implementation packet may include:
- a single SQLite connection factory that uses the same resolved DB path as the application, sets `sqlite3.Row`, and fails closed on a wrong/missing database path;
- concrete ExternalOperation repository/UoW methods;
- concrete AuthorizationFence and Payment capabilities;
- one capability builder that injects the same connection into all capabilities;
- explicit backend consistency guard;
- read-only schema readiness checks that do not mutate schema;
- tests authored under explicit permission.

The adapter must never call `get_db()` internally and must never open a second connection. It must not perform DDL or migrations.

### A2-Wiring — separate application integration gate

Only after adapter acceptance:
- construct one `SQLiteTransactionSessionFactory` and one `DefaultTransactionManager` in the application composition root;
- preserve existing production startup until a separate rollout approval;
- prove all capabilities share one physical connection;
- do not change `STORAGE_BACKEND`, Infrlo environment, production DB path or production service without separate approval.

## 7. Acceptance evidence required before WP-B

WP-A2 must demonstrate:
- a concrete repository and fence capability, not a fake;
- one connection object is shared by payment, fence and ExternalOperation capabilities;
- one manager-owned begin/commit-or-rollback/close lifecycle;
- no nested `get_db()`, no second connection and no network call inside the transaction;
- schema readiness is read-only and fails closed on missing constraints/tables;
- exact uniqueness/CAS/lease/audit/outbox semantics are implemented against the approved schema;
- separate tests cover success, conflict, rollback, cleanup failure and two-session contention.

Test authoring and execution are separate approvals. No tests or compile were run for this feasibility review.

## 8. Explicitly prohibited at this stage

No:
- schema/DDL/migration code;
- database or Neon access/change;
- Infrlo environment change;
- runtime composition or `main.py` wiring;
- payment workflow migration;
- provider or Telegram calls;
- GitHub Actions;
- compile or tests;
- production, deployment, merge or PR workflow changes.

## 9. Decision

**WP-A2 is blocked on schema design, not on the transaction-manager/session abstraction.** The current foundation has a viable injection seam, but the required durable domain model does not yet exist in the inspected schema.

Recommended next action: prepare an owner decision packet for the ExternalOperation + UserAuthorizationFence SQLite schema contract only. After that decision, request separate permission for adapter implementation and test authoring. WP-B remains deferred until the concrete same-session composition passes its acceptance gate.

## 10. Verification record

- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Source files were fetched from the branch and read at the fingerprints in section 2.
- Static scans of the inspected `storage.py` and `commercial_storage.py` DDL paths found zero occurrences of the ExternalOperation/UserAuthorizationFence schema identifiers searched.
- No source/test/schema files were changed by this review.
- No tests, compile, Actions, DB/Neon, Telegram/provider, production, deployment, merge or PR workflow were performed.
