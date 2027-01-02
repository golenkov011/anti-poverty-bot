# G371 — PostgreSQL USER_DATA adapter readiness audit

Date: 2026-12-28  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Inspection base: `eff59d4e7677f75171c970e860f6a5131bd412f3`  
Scope: read-only static inspection of the current branch. No source, schema, migration, database, deployment, or runtime changes.

## 1. Executive finding

**PostgreSQL USER_DATA is not implemented and is deliberately fail-closed. It is not safe to enable the PostgreSQL backend for flows that now depend on USER_DATA.**

The finding is confirmed at three separate layers:

1. `commercial_storage._user_data_transaction_manager()` explicitly rejects every backend other than SQLite with `StorageError("PostgreSQL user-data lifecycle adapter is not implemented; operation refused")`.
2. The only concrete transaction session inspected is `SQLiteTransactionSession`; its session methods and builder are bound to `sqlite3.Connection`.
3. `sqlite_capability_builder(..., USER_DATA)` constructs all current USER_DATA capabilities using SQLite adapters. No PostgreSQL USER_DATA session, capability builder, or adapter classes were found in the inspected repository tree.

The existing PostgreSQL integration suite exercises legacy storage functions and PostgreSQL schema initialization. It does **not** prove the new USER_DATA UoW contract because the USER_DATA manager rejects PostgreSQL before opening a UoW. No live PostgreSQL test was run as part of this audit.

## 2. Current USER_DATA contract inventory

The backend-neutral contract is defined by `UserDataCapabilitySet` and `UserDataComposedUnitOfWork` in `transaction_uow.py`. The current composition has ten required capabilities:

| Capability | Contract / critical behavior | SQLite implementation | PostgreSQL status |
|---|---|---|---|
| Authorization fence | Same-user lock first; fail closed for absent/blocked fence; versioned transitions | `SQLiteAuthorizationFenceCapability` | Missing |
| Privacy consent | Read current acceptance, authorized active-task projection, pre-delivery authorization | `SQLiteUserDataPrivacyConsentCapability` | Missing |
| Lifecycle | Explicit accept, atomic revoke + product-data erase, account-close fencing and receipt-gated close | `SQLiteUserDataLifecycleCapability` | Missing |
| Paid follow-up | Atomic entitlement/consent reads, progress, task completion/reschedule/carry-forward, task and plan history, reminder delivery authorization | `SQLiteUserDataPaidFollowupCapability` | Missing |
| AI consent | Explicit AI consent/revoke, quota/request reservation, dispatch and answer-delivery gates | `SQLiteUserDataAIConsentCapability` | Missing |
| Diagnostic progress | Save/read completed and unfinished progress, delete after revoke | `SQLiteUserDataDiagnosticProgressCapability` | Missing |
| Reminder settings | Consent- and entitlement-fenced settings read/update; opt-out behavior | `SQLiteUserDataReminderSettingsCapability` | Missing |
| Expense breakdowns | Consent/entitlement-fenced save, consent-fenced read, deletion after revoke/expiry | `SQLiteUserDataExpenseBreakdownCapability` | Missing |
| Financial history | Bounded newest-first read under same-user fence and exact privacy version | `SQLiteUserDataFinancialHistoryCapability` | Missing |
| Diagnostic finalization | One atomic transaction for profile, progress removal, financial snapshot, plan archive, tasks, reminders, revision and diagnostic linkage | `SQLiteUserDataDiagnosticFinalizationCapability` | Missing |

This is a full required capability set, not an optional subset. `DefaultTransactionManager.user_data_unit_of_work()` type-checks every capability before yielding the composed UoW. A partial PostgreSQL set must be rejected rather than silently substituting legacy storage calls.

## 3. Concrete integration gaps

### 3.1 Session and factory

- `TransactionBackendSession` already defines the backend-neutral lifecycle and capability factory contract.
- `SQLiteTransactionSession` implements it with one private SQLite connection, explicit `BEGIN IMMEDIATE` for writes, read-only pragma for reads, one commit/rollback attempt and connection close.
- `SQLiteTransactionSessionFactory` and `create_sqlite_transaction_manager()` are the concrete composition path currently present.
- No PostgreSQL transaction session/factory implementing the same contract was found.
- The SQLite builder checks `sqlite3.Connection` and `connection.in_transaction`; it cannot be reused as a PostgreSQL builder.

### 3.2 Capability composition

- The SQLite USER_DATA builder creates the authorization fence and nine domain capabilities on one connection and shares the SQLite lock-order tracker where required.
- The PostgreSQL equivalent must construct all ten interfaces over the same psycopg connection and one transaction.
- No adapter may call high-level `commercial_storage` functions that open another `get_db()` connection or commit independently. That would break atomicity and fence ordering.

### 3.3 SQL and locking semantics

The PostgreSQL implementation cannot be a mechanical replacement of `?` with `%s`. Each adapter needs explicit PostgreSQL SQL and concurrency semantics:

- Same-user Authorization Fence row locking must be the first protected resource in every applicable UoW.
- Lock order must be documented and enforced consistently across fence, profile/progress, subscription/entitlement, plan/task, AI quota/request, reminder, expense and history rows.
- Use `SELECT ... FOR UPDATE` and exact ownership predicates where the contract requires serialization.
- Check affected-row counts/RETURNING results; stale or missing rows must fail closed.
- Preserve atomicity for multi-table mutations, especially privacy revoke, account close, AI reservation, task completion/carry-forward and diagnostic finalization.
- Keep provider/Telegram/AI network calls outside the database transaction.
- Preserve idempotency and rollback behavior. Never translate arbitrary integrity/database errors into success or "already processed".

### 3.4 Schema and migration boundary

This audit did not authorize or inspect live schema changes. A PostgreSQL adapter must first be mapped against the existing canonical PostgreSQL schema and its constraints. In particular, verify the exact representation and constraints for the Authorization Fence, privacy acceptances, diagnostic progress, AI consent/usage/requests, paid tasks and reminders, expense breakdowns, financial snapshots, plan revisions and diagnostic links.

Do not create tables, indexes, constraints, or migrations as part of this audit. Any missing schema object requires a separate additive migration design and explicit approval before implementation.

## 4. Runtime call-site exposure

The current wrapper is used by already-migrated product flows, including:

- explicit privacy consent acceptance and revoke;
- account-close begin/finalize;
- diagnostic progress read/save/delete and diagnostic finalization;
- financial-history and active/archived task reads;
- paid progress, task completion, reschedule and carry-forward;
- AI consent/revoke, reservation, dispatch authorization and answer-delivery authorization;
- reminder settings and reminder worker authorization;
- expense-breakdown save/read/delete.

Because the shared manager rejects PostgreSQL, these flows cannot be considered PostgreSQL-ready merely because legacy PostgreSQL storage functions exist or because PostgreSQL schema initialization tests pass.

The audit does not claim that every legacy storage function has been migrated. It only records the current USER_DATA call paths and the fail-closed backend boundary.

## 5. Existing PostgreSQL tests: what they do and do not prove

`tests/test_postgres_integration.py` is opt-in and protects its target with `RUN_POSTGRES_INTEGRATION`, `POSTGRES_TEST_DATABASE_URL`, and `POSTGRES_TEST_ALLOWED_HOST`. It includes legacy schema initialization, money migration, profile/progress and selected commercial-storage scenarios.

It does not currently establish:

1. PostgreSQL `TransactionBackendSession` lifecycle behavior.
2. PostgreSQL USER_DATA capability composition and complete interface conformance.
3. Fence-first lock order and concurrent revoke/read/write behavior.
4. Atomic rollback for the new USER_DATA multi-table operations.
5. PostgreSQL parity for AI consent/request gates, paid follow-up, reminders, expense records, financial history or diagnostic finalization.

No PostgreSQL URL was accessed and no test was run for this audit.

## 6. Recommended implementation sequence

Keep the work in small, reviewable slices and do not enable PostgreSQL prematurely.

1. **G372 — schema/SQL mapping packet:** inspect the canonical PostgreSQL DDL and every SQLite USER_DATA adapter query; map table/column/type/constraint requirements and PostgreSQL equivalents. Identify schema gaps without applying changes.
2. **G373 — PostgreSQL session/factory foundation:** implement the one-connection transaction lifecycle and fail-closed capability construction. Add tests for begin/commit/rollback/close, pre-existing transaction rejection and read/write mode. Do not expose a partial USER_DATA UoW.
3. **G374 — Authorization Fence + privacy/lifecycle:** implement exact fence locking, consent reads and atomic lifecycle operations. Test absent fence, blocked fence, stale version, revoke rollback and account-close receipt.
4. **G375 — diagnostic progress + financial history + finalization:** implement atomic profile/history paths and rollback/idempotency tests.
5. **G376 — paid follow-up + reminder settings + expense breakdowns:** implement entitlement/consent checks, task operations and ownership isolation.
6. **G377 — AI consent and request gates:** implement explicit consent, atomic quota/request reservation, pre-dispatch and answer-delivery checks.
7. **G378 — full parity and concurrency suite:** run the same behavior contract against SQLite and an isolated PostgreSQL test database; verify lock contention, rollback, stale fences, ownership, idempotency and schema constraints.
8. Only after parity tests and a separate production readiness review should any production backend switch be considered. Backend activation and deployment remain separate approval gates.

The ordering is deliberate: all slices build on a proven session and fence boundary. Do not create a partially functioning adapter that allows some USER_DATA operations while others fail at runtime.

## 7. Risk register

| Risk | Severity | Required control |
|---|---|---|
| PostgreSQL path reaches a migrated command and fails at UoW construction | Critical availability | Keep explicit fail-closed guard; do not activate backend |
| Partial adapter omits one capability | Critical correctness | Require exact full `UserDataCapabilitySet` and manager type checks |
| Fence lock is not first or is taken on another connection | Critical privacy/security | One connection, one transaction, fence-first lock-order tests |
| Multi-table operation split across transactions | Critical data integrity | Connection-bound capability methods and rollback integration tests |
| SQLite SQL/locking assumptions copied to PostgreSQL | High correctness/concurrency | Explicit dialect mapping and real PG tests |
| Legacy functions silently bypass UoW | High privacy/security | Call-site audit and tests for every migrated handler/worker |
| PostgreSQL tests point at production | Critical data safety | Keep exact host allowlist and separate credentials/database |

## 8. Verdict

- Backend-neutral USER_DATA contracts: **present**.
- SQLite USER_DATA adapters and composition: **present in source**.
- PostgreSQL USER_DATA session/factory: **not found**.
- PostgreSQL USER_DATA capability adapters: **not found**.
- PostgreSQL USER_DATA integration/parity tests: **not present in the inspected test coverage**.
- Production PostgreSQL readiness for migrated USER_DATA flows: **not ready; fail-closed**.
- Test execution and live database verification in this audit: **not performed**.

No code or schema changes were made. No Actions, Telegram API, Neon, Infrlo, merge, or deploy operations were performed.
