# G297 — WP-A SQLite adapter and application-wiring feasibility audit

**Repository:** `golenkov011/anti-poverty-bot`  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Baseline HEAD:** `e652980348c801857783d19d5afdffa7e3118e1e`  
**Audit type:** documentation-only, bounded static source inspection  
**Status:** WP-A implementation is **not yet ready for approval**; concrete persistence and composition dependencies remain open.

## 1. Scope and limits

This audit answers the G296 G297 questions:

1. enumerate current ExternalOperation repository/UoW implementations and callers;
2. verify the existing SQLite transaction session factory and capability-builder seam;
3. determine whether a production adapter can be added without a schema change;
4. identify the smallest safe next step without changing source code.

The audit inspected the baseline Git tree and source contents for:

- `external_operation_repository.py`;
- `external_operation_contract_fakes.py`;
- `external_operation_coordinator.py`;
- `transaction_uow.py`;
- `transaction_manager.py`;
- `sqlite_transaction_session.py`;
- `storage.py`;
- `commercial_storage.py`;
- `main.py`;
- `bot.py`, `commercial.py`, and `app/polling.py`.

This is a static, bounded inspection. It does not prove runtime reachability, database isolation, SQL correctness, concurrency safety, or complete absence of a symbol in every possible dynamically imported path. No tests, compilation, application startup, database access, migration, Telegram/provider call, Actions run, or production operation was performed.

## 2. ExternalOperation repository and UoW inventory

### 2.1 Contracts

`external_operation_repository.py` defines:

- `ExternalOperationUnitOfWork` as a Protocol;
- `ExternalOperationRepository` as a Protocol;
- `ReadOnlyExternalOperationQueries` as a Protocol.

The repository contract exposes `unit_of_work(write=...)` and read-only `schema_ready()`. The UoW contract includes identity resolution/alias registration, insert, claim, transition, expiry, reconciliation, audit append, notification enqueue, due scans, unresolved scans, and product/payment scope locks.

A Protocol is an interface contract, not a persistence implementation. No concrete SQLite or PostgreSQL repository class was identified in the inspected production source tree.

### 2.2 Existing fake

`external_operation_contract_fakes.py` contains:

- `InMemoryExternalOperationUnitOfWork`;
- `InMemoryExternalOperationRepository`.

This fake stores operations, aliases, audit events and notifications in Python dictionaries/sets and uses an in-memory snapshot for rollback behavior. Its own module documentation explicitly limits it to pure/application contract checks; it does not establish SQLite/PostgreSQL isolation, durable proof issuance, or multi-connection safety.

It is therefore not a production persistence adapter and cannot satisfy durable recovery requirements.

### 2.3 Coordinator callers and runtime wiring

`external_operation_coordinator.py` accepts an injected `ExternalOperationRepository`. It offers both caller-owned `*_in` methods and standalone wrappers that open their own repository UoW. The coordinator contains a scope-lock helper; the current implementation can acquire payment/product scope locks itself. This remains inconsistent with the approved WP-A/O282 ownership rule until caller-owned paths are lock-neutral and the appropriate capability owner acquires each lock.

The bounded scan of `bot.py`, `commercial.py`, `commercial_storage.py`, `main.py`, and `app/polling.py` found no direct `ExternalOperationCoordinator` construction or injection. No production composition root for the coordinator/repository was identified.

Consequently, a repository implementation alone would not activate the approved workflows. Runtime callers and the application composition seam remain a separate integration dependency and must not be silently bundled into WP-A without explicit scope approval.

## 3. Transaction manager and SQLite session seam

### 3.1 Existing manager

`transaction_manager.py` contains `DefaultTransactionManager`. It owns one session lifecycle, one commit attempt, at most one rollback after a successful begin, and final session close. It exposes narrow payment and readiness compositions.

`transaction_uow.py` defines the backend-neutral protocols and purpose/capability types. The current payment composition is limited to the four payment write purposes; readiness is read-only.

### 3.2 Existing SQLite adapter

`sqlite_transaction_session.py` contains:

- `SQLiteTransactionSession`;
- `SQLiteTransactionSessionFactory`.

The factory accepts two injected callables:

1. a connection factory that must return a fresh, idle `sqlite3.Connection`;
2. a capability builder receiving the private connection and transaction purpose.

The session verifies foreign-key enforcement and read-only mode where applicable, begins an explicit transaction, constructs one capability set, and retains connection-close ownership. It does not select an application database path, read environment variables, import legacy storage helpers, or implement domain repositories.

This is a useful low-level lifecycle adapter, but it is not a complete production backend. The capability builder is a mandatory missing composition dependency.

### 3.3 Capability implementation gap

For a payment UoW, the manager requires a `PaymentCapabilitySet` containing concrete implementations of:

- `AuthorizationFenceCapability`;
- `PaymentTransactionCapability`;
- `PaymentExternalOperationCapability`.

For readiness, it requires a concrete `ReadinessQueryCapability`.

The inspected source contains these Protocols and the session's injection seam, but no concrete SQLite builder implementing the required capabilities was identified. In particular, no concrete durable ExternalOperation repository/UoW adapter was found.

The generic `ExternalOperationUnitOfWork` also contains broader product, notification and queue operations which are not part of the current narrow `PaymentExternalOperationCapability`. WP-A must not solve this by widening the payment capability or smuggling unrelated capabilities into it. Any broader composition requires its own approved purpose/capability contract.

## 4. Existing application database connection path

`storage.py` defines `get_db()`. In SQLite mode it selects `SQLITE_DB_PATH` (default `users_data.db`), opens `sqlite3.connect(...)`, sets `row_factory`, yields the connection, and closes it in the context manager's `finally` block.

That context manager is not itself a zero-argument connection factory returning a caller-owned connection: it owns a context-managed lifetime and closes the yielded connection on exit. Passing it directly to `SQLiteTransactionSessionFactory` would violate the factory contract.

A separate injected connection factory could open a fresh SQLite connection using the intended application database selection, but that composition does not currently exist. Its path-selection policy, connection options, row factory, transaction mode, and ownership boundary must be deliberately specified. It must not create a second database file accidentally or drift from the active legacy storage location.

`main.py` currently imports and invokes `init_db()` and `init_commercial_db()` before constructing the Telegram bot. It does not construct `SQLiteTransactionSessionFactory`, `DefaultTransactionManager`, a capability builder, a concrete ExternalOperation repository, or an ExternalOperation coordinator. The existing startup path therefore does not wire the new transaction foundation into the application.

## 5. Schema feasibility

The inspected active schema-initialization files, `storage.py` and `commercial_storage.py`, did not contain DDL for the ExternalOperation persistence model or the UserAuthorizationFence model. Neither file contained the relevant table identifiers in the inspected source snapshot.

The current source therefore does not provide evidence that the required durable ExternalOperation and authorization-fence tables/constraints already exist in the active SQLite schema. A concrete adapter would need durable storage for operation identity/aliases, state and fencing/lease fields, audit evidence, and any approved notification outbox fields. The exact table/constraint design must follow the already approved contracts and the later schema gate; it must not be improvised inside WP-A.

**Conclusion on “without schema change”: not established and currently unsupported by source evidence.** A pure application-wiring change might be possible only after a concrete adapter and its storage prerequisites are proven. A production-capable durable adapter cannot presently be declared schema-neutral. Do not write an adapter against assumed tables or let runtime startup create/migrate schema implicitly.

## 6. WP-A dependency matrix

| Dependency | Current evidence | WP-A implication |
|---|---|---|
| TransactionManager | Concrete manager exists | Lifecycle primitive available |
| SQLite session | Concrete session and factory exist | Low-level backend session available |
| Connection factory | Injected callable required; no app composition found | Must be designed and explicitly scoped |
| Capability builder | Injected callable required; no concrete builder found | Blocking dependency |
| ExternalOperation repository | Protocol only in production contract | Blocking durable persistence dependency |
| ExternalOperation UoW | Protocol only in production contract | Blocking durable persistence dependency |
| In-memory fake | Concrete fake exists | Contract-only; not production |
| Authorization-fence capability | Protocol only in inspected transaction contract | Blocking payment composition dependency |
| Payment capability | Protocol only in inspected transaction contract | Blocking payment composition dependency |
| Readiness capability | Protocol only in inspected transaction contract | Blocking readiness composition dependency |
| Main application wiring | Legacy init functions only | No runtime activation path |
| Coordinator callers | No direct runtime construction found in bounded caller scan | Separate integration work remains |
| Existing schema | No relevant DDL found in inspected active init files | Schema neutrality not proven |

## 7. Recommended safe sequence

1. **Do not approve a production adapter as a no-schema-change task.** The current evidence does not support that claim.
2. Keep WP-A split into two independently reviewable scopes:
   - **WP-A1 — lock-neutrality and contract alignment:** remove coordinator-owned lock acquisition from caller-owned ExternalOperation methods and make the payment lock exclusively owned by `PaymentTransactionCapability`, without adding a database adapter or wiring production.
   - **WP-A2 — SQLite persistence/composition design:** first produce a separate exact schema/adapter dependency specification for the approved operation/fence model, including connection-factory ownership and the capability-builder construction. This is design only until its own schema and implementation gates are approved.
3. Before any production adapter implementation, close the schema gate and provide a concrete table/constraint map plus migration/rollback plan. No implicit DDL in `schema_ready()` or startup.
4. Only after a concrete adapter exists and has separate approval should application wiring be planned. Keep `main.py` and production startup untouched until that wiring is explicitly authorized.
5. Refresh source SHAs before any future edit. `commercial_storage.py` and `commercial.py` must continue to be edited sequentially, never in parallel.

## 8. Explicit non-actions

This G297 audit changed no application source, tests, schemas, migrations, runtime wiring, environment variables, database state, Telegram/provider state, GitHub Actions configuration, production service, deployment, merge, or pull-request workflow.

No test or compile result is claimed. No runtime or concurrency property is certified.

## 9. G297 decision

**WP-A is not implementation-ready as a combined “wire the existing SQLite adapter” task.** The manager/session lifecycle exists, but the durable repository/UoW, concrete capability builder, application connection-factory composition, and runtime call-site integration are absent from the inspected production path. Schema neutrality is unproven.

The next safe owner gate is to authorize only WP-A1 lock-neutrality/contract alignment (with its exact file list and explicit test-authoring/execution permissions), or to request further documentation-only schema/adapter design first. This audit grants no implementation permission.
