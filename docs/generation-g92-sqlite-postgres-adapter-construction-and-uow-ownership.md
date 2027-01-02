# G92 — SQLite/PostgreSQL adapter construction and UoW ownership contract

**Статус:** STATIC ADAPTER DESIGN / NOT IMPLEMENTED  
**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Основа:** G68–G70, G89, G91 and current repository Protocols.  
**Ограничения:** проектирование без кода/схем/БД. Никакие тесты, компиляция, Actions, Neon, Infrlo, Telegram, AI provider, production или PR workflow не запускались/не менялись.

## 1. Цель

G91 зафиксировал composed transaction semantics. G92 определяет, как adapters получают зависимости и кто владеет соединением, транзакцией, commit/rollback и lock order в SQLite и PostgreSQL.

Ключевой принцип: **connection ownership belongs to the transaction manager, not to an individual repository method.** Domain repositories получают уже открытую транзакцию/connection через injected UoW context и не могут создать скрытое второе соединение.

## 2. Слои и владение

| Слой | Владелец | Разрешено | Запрещено |
|---|---|---|---|
| Composition root | main/application bootstrap | выбрать backend config, построить factories/adapters/coordinators | DDL, бизнес-решения, секреты в логах |
| Connection factory | infrastructure | открыть соединение к явно заданной БД | скрытый fallback на production path |
| Transaction manager | infrastructure | begin/commit/rollback, connection lifetime, lock scope | бизнес-политика и сетевые вызовы |
| Composed UoW | application/infrastructure boundary | выдать domain ports на одном connection/transaction | независимые commits/nested UoW |
| Domain repository adapter | infrastructure | SQL, CAS, rowcount, mapping DTO | открытие отдельной connection внутри метода |
| Coordinator | application | порядок операций, context capture, Saga transitions | raw SQL/connection lifecycle |
| Handler/worker | presentation/background | вызвать coordinator и gateway | прямые multi-table storage calls |

## 3. Constructor contracts

Ниже — обязательные параметры и инварианты, а не утверждение о существующих классах.

### 3.1 Connection factory

Логический интерфейс: ConnectionFactory.connect() -> Connection.

Constructor policy:
- factory создаётся только composition root;
- target database identity передаётся явно;
- production/test selection не определяется внутри repository;
- factory не создаёт схему и не запускает миграции;
- credentials/DSN не попадают в repr, exception text, telemetry или audit;
- соединение возвращается transaction manager и закрывается им.

### 3.2 Transaction manager

Логический интерфейс: TransactionManager.unit_of_work(write, purpose) -> ComposedUnitOfWork; TransactionManager.schema_ready() -> ReadinessReport.

Требования:
- один UoW = одна connection = одна transaction;
- write UoW начинает transaction до чтения lock/fence rows;
- clean exit → ровно один commit;
- exception → rollback;
- commit/rollback errors mapped to typed persistence errors without exposing connection strings;
- connection always closed;
- no nested UoW;
- no network I/O;
- schema_ready is strictly read-only.

### 3.3 Adapter constructors

Каждый adapter получает transaction-bound connection/context, а не глобальный factory. Например:
- ProductSQLiteUnitOfWork(tx, UserDataContext);
- PaymentPostgresUnitOfWork(tx).

Важна семантика:
- adapter не начинает/завершает transaction;
- adapter не открывает другую connection;
- adapter не меняет target database;
- adapter проверяет owner/context на каждой операции;
- adapter выполняет exact CAS/rowcount;
- adapter не делает DDL;
- adapter не вызывает Telegram/provider.

## 4. Composed UoW capability matrix

Один transaction manager может предоставлять разные наборы ports по purpose.

| Purpose | Ports/capabilities | Locks | Must not include |
|---|---|---|---|
| GENERATION_OPEN | Generation + Consent evidence | lifecycle mutex | Product/payment/AI provider |
| PRODUCT_WRITE | Generation fence + Consent + Product | lifecycle mutex → generation | Payment scope, network |
| PRODUCT_FINALIZE_DIAGNOSTIC | Generation + Consent + Product + diagnostic receipt | lifecycle mutex → generation | AI budget, Payment |
| REMINDER_AUTHORIZE | Generation + Consent + entitlement read port + ReminderQueue | lifecycle mutex → generation → occurrence | Telegram send |
| REMINDER_FINISH | ReminderQueue occurrence/lease | exact occurrence lease/fence | long lifecycle lock, Telegram |
| PAYMENT_ACTIVATE | Payment | payment mutex | generation lock |
| PAYMENT_REFUND_FINALIZE | Payment + payment operation journal | payment mutex → exact payment/chain rows | generation/product |
| AI_RESERVE | Global AI accounting + Generation + Consent + AI quota/request + External operation | G41/G42 global budget → lifecycle → generation → consent → quota → request → external operation | provider call |
| AI_SETTLE | Global AI accounting + AI request + External operation | canonical G41/G42 order | Telegram delivery |
| AI_DELIVERY_AUTHORIZE | Generation + Consent + entitlement + AI request state | lifecycle mutex → generation → consent → request | Telegram send |
| LIFECYCLE_CLOSE_STEP | Generation + Consent evidence + lifecycle journal + deletion ledger checkpoint | lifecycle mutex → generation → close operation/step | arbitrary payment data deletion |
| OPERATION_RECOVERY_SCAN | narrow operation repositories | bounded per-item locks only | unbounded table scan |

A composed UoW must reject access to capabilities outside its purpose. This is a type/API guard, not only a comment.

## 5. SQLite-specific adapter contract

### 5.1 Connection lifecycle

1. Explicit injected connection factory opens the intended SQLite file.
2. Transaction manager configures row factory, foreign-key policy, busy timeout and isolation settings explicitly.
3. For write UoW, acquire the write transaction before reading lifecycle/budget state (BEGIN IMMEDIATE or proven equivalent).
4. Build transaction-bound UoW adapters sharing that connection.
5. On clean exit commit once; on any exception rollback.
6. Close connection in finally.

No adapter may call sqlite3.connect, resolve a default DB path, or consult production environment variables.

### 5.2 Lock emulation

SQLite has a coarser write lock than PostgreSQL row locks. Equivalent logical fences require:
- one write transaction before reading state;
- exact owner/status/version predicates;
- uniqueness constraints for operation/event/receipt identities;
- bounded transactions;
- no network wait inside write transaction;
- busy/locked errors mapped to typed retryable failures.

A busy retry is safe only while no external side effect has started. Never replay a provider/Telegram call as a DB retry.

### 5.3 SQLite schema/readiness

- readiness checks expected schema version, required tables/indexes/constraints and migration receipts;
- readiness never runs CREATE/ALTER/UPDATE/backfill;
- legacy migrations run only through explicit migration runner against a verified target path;
- URI mode=rw/no-create behavior may be used for read-only inspection where applicable;
- do not create an empty DB silently when a path is wrong.

## 6. PostgreSQL-specific adapter contract

### 6.1 Connection lifecycle

1. Injected factory opens connection to explicitly selected target.
2. Transaction manager configures READ COMMITTED or approved isolation explicitly.
3. UoW starts transaction.
4. Acquire durable mutex rows in canonical order using row locks/CAS.
5. Expose all participating repositories on the same connection.
6. Commit/rollback once; close connection.

### 6.2 Lock and write rules

- generation_user_locks (or approved shared lifecycle lock table) is the single source for lifecycle fence.
- Payment lock table is separate.
- Global AI budget lock is separate and first in G41/G42 AI transaction order.
- Every state transition checks expected status/version and rowcount=1.
- Composite ownership keys/FKs enforce user_id + generation_id where applicable.
- Unique indexes enforce stable operation_id/event_id/receipt identity.
- SQLSTATE mapping distinguishes deadlock, serialization, constraint conflict, connection failure and unknown commit outcome.
- Retry deadlock/serialization only when no external side effect occurred and operation idempotency is established.

No adapter may create its own competing lock table for the same lifecycle domain.

## 7. Repository adapter construction matrix

| Adapter | Required injected context | Must share transaction with | Scope |
|---|---|---|---|
| GenerationRepository | transaction-bound connection | Consent + Product + lifecycle journal when composed | user/generation |
| ConsentRepository (new) | transaction-bound connection | Generation lifecycle | consent subject/policy evidence |
| ProductRepository | connection + immutable UserDataContext | Generation/Consent for writes | user/generation |
| ProductPlanRepository | connection + immutable UserDataContext | Product core where one use case spans both | user/generation |
| ExpenseBreakdownRepository | connection + immutable UserDataContext | Product/lifecycle fence | user/generation |
| ReminderSettingsRepository | connection + immutable UserDataContext | Generation/Consent | user/generation |
| ReminderQueueRepository | connection + exact occurrence/lease | Generation/Consent/entitlement for authorization | generation occurrence |
| ExternalOperationRepository | connection + operation domain scope | lifecycle or payment scope as applicable | PRODUCT or PAYMENT |
| PaymentRepository (new) | connection + PaymentOwnerKey | Payment operation journal | user/payment |
| AIAccountingRepository (new) | connection + global budget period and user quota context | Generation/Consent/ExternalOperation in reservation/settlement | global + user quota, separate ledgers |
| LifecycleOperationRepository (new) | connection + exact generation | Generation/Consent/DeletionLedger | user/generation |
| DeletionLedgerGateway | explicit service/client | outside SQL transaction; durable intent first | opaque deletion event |

## 8. Commit ambiguity and recovery

A DB commit can succeed at the server while the client loses the acknowledgement. Therefore:
- every logical operation has stable operation_id;
- every append-only accounting/deletion/audit event has stable event_id;
- after ambiguous commit, reopen a new connection and query exact IDs/fingerprints;
- do not generate new IDs and blindly repeat;
- if exact record exists with matching fingerprint, treat local commit as applied;
- if absent and database consistency guarantees permit, retry same operation;
- if conflicting evidence exists, stop as NEEDS_REVIEW;
- network side effects remain UNKNOWN until independently reconciled.

A transaction manager cannot solve external ambiguity; it only guarantees local transaction boundaries.

## 9. Error taxonomy

| Category | Examples | Caller policy |
|---|---|---|
| Context conflict | stale generation, consent mismatch | fail closed; no fallback |
| CAS conflict | rowcount 0, version mismatch | reread exact state; no blind overwrite |
| Constraint conflict | duplicate operation/receipt | compare exact fingerprint; same ID/different payload → conflict |
| Busy/deadlock/serialization | SQLite busy, PG deadlock/serialization | retry local transaction only if no external side effect |
| Persistence unavailable | connection refused/timeout | fail closed for writes/consent/payment |
| Commit outcome unknown | connection lost during commit | read exact stable IDs/fingerprints before retry |
| Schema not ready | missing table/version/constraint | stop startup; explicit migration gate |
| External outcome unknown | Telegram/provider timeout | Saga UNKNOWN/reconciliation; not DB retry |

## 10. Constructor and contract test requirements

For each backend adapter:
1. Inject a fake connection factory and assert exactly one connection per UoW.
2. Assert all composed ports share the same connection identity.
3. Assert nested UoW is rejected.
4. Assert no connection is opened at import time.
5. Assert read-only readiness issues no DDL/DML.
6. Assert write UoW begins before lifecycle/budget reads.
7. Assert clean exit commits once; exception rolls back once.
8. Assert connection closes after commit/rollback failure.
9. Assert no method reads environment variables or default production path.
10. Assert exact rowcount/CAS and unique identity semantics.
11. Assert no network gateway can be called from repository/UoW.
12. Run the same contract suite against SQLite and PostgreSQL test adapters.
13. Add commit-ack-loss fault injection and verify read-after-commit recovery.
14. Assert transaction purposes cannot access unauthorized ports.

These are proposed tests, not executed tests.

## 11. Readiness report contract

Readiness result must be structured and non-secret:
- backend kind;
- environment label (non-sensitive);
- schema version;
- required migration receipt versions;
- required table/index/constraint checks;
- ownership manifest version;
- adapter capability version;
- status READY / NOT_READY / UNKNOWN;
- safe diagnostic codes.

It must never include raw DSN, password, token, connection string, exact user data or financial data.

Readiness is not a migration. Migration runner remains separate and requires explicit target verification/approval.

## 12. Owner permissions and next step

G92 is a static constructor/UoW design and requires no additional owner approval.

Explicit permission will be required before:
- creating/changing database schemas or migration files that affect runtime;
- connecting to any DB, including isolated test branch, if existing restrictions still apply;
- running tests/compile/Actions where previously restricted;
- changing production storage/backend selection or environment variables;
- deploying/restarting/merging or changing PR workflow;
- approving G34/D-01–D-10 and policy decisions.

Next safe package: G93 — migration/readiness contract decomposition by schema context (S0/C1/P1/P2/PAY1/AI1/OPS1), including exact migration receipts, preflight/postconditions and rollback/forward-recovery rules. No DDL or database connection.

## 13. Итог

G92 makes the adapter ownership rule concrete: one transaction manager owns one connection and one transaction; all repositories participating in an atomic use case are transaction-bound views over that same resource. Separate commits are modeled as Saga steps. SQLite and PostgreSQL differ in physical locking, not in observable safety guarantees.

**Release remains NO-GO.** No runtime or database evidence was produced in G92.
