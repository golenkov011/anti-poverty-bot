# G498 — PostgreSQL live AI path and test-coverage boundary audit

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `cb3389d99bddd78ba2fe32763d9363d5d7776b24`
Scope: documentation-only verification of the PostgreSQL backend boundary for the live AI `/ask` flow and the exact scope of existing tests. No source, tests, SQL/schema/migrations, database, provider, Telegram, Actions, merge or deployment changes were made.

Related contracts: G42, G201, G463, G464, G467, G496, G497.

## 1. Executive conclusion

The repository has PostgreSQL support for several legacy direct-storage AI accounting functions, including direct reservation and settlement. That must not be confused with PostgreSQL support for the current live `/ask` path.

The live `/ask` handler calls `_user_data_transaction_manager()` for both reservation and dispatch authorization. That factory explicitly refuses every backend except SQLite and raises `StorageError("PostgreSQL user-data lifecycle adapter is not implemented; operation refused")`. Therefore, when `STORAGE_BACKEND=postgres`, the current live `/ask` path fails during preparation before it can call the AI provider.

Existing PostgreSQL integration tests exercise legacy direct AI functions (`reserve_ai_request`, `begin_ai_request`, `settle_ai_request_by_id`, and related SQL). They do not prove that the live fence-first AI UoW works on PostgreSQL, because the production UoW factory used by `/ask` explicitly rejects PostgreSQL.

This narrows the readiness statement:
- PostgreSQL legacy AI accounting SQL exists and has integration-test coverage.
- PostgreSQL live AI consent/reservation/dispatch UoW is not wired through the current application factory.
- PostgreSQL AI ExternalOperation/evidence lifecycle is not implemented in the inspected runtime path.
- No conclusion about a complete PostgreSQL AI lock order can be made from legacy SQL tests alone.

## 2. Direct source evidence

### 2.1 Application UoW factory is SQLite-only

Source: `commercial_storage.py`, lines 44–56.

`_user_data_transaction_manager()`:
- checks `_backend()`;
- raises a StorageError whenever the backend is not SQLite;
- imports `create_sqlite_transaction_manager`;
- creates the manager with a SQLite connection factory.

The live `/ask` handler uses this function twice:
- once to call `uow.ai_consent.reserve_ai_request(...)`;
- once to call `uow.ai_consent.authorize_ai_dispatch(...)`.

The same factory is used by privacy revoke/account-close lifecycle operations. Thus, the PostgreSQL failure is not an inferred limitation of a particular SQL statement; it is an explicit application-level fail-closed boundary.

### 2.2 PostgreSQL session is a dependency-injected transaction shell

Source: `postgres_transaction_session.py`, lines 300–357 and 142–180.

`PostgresTransactionSessionFactory` receives:
- a connection factory;
- a capability builder.

It configures an idle psycopg connection and returns a `PostgresTransactionSession`. The session delegates USER_DATA capability construction to the injected builder and verifies only that the returned object has the expected capability-set type.

The inspected runtime tree contains `postgres_transaction_session.py`, but no concrete PostgreSQL AI/user-data capability implementation module. This file therefore proves session lifecycle and dependency-injection support, not AI fence/quota/ExternalOperation SQL behavior.

The PostgreSQL reminder dispatch path explicitly fails closed until its adapter exists. That is additional evidence that the session shell is not equivalent to a complete set of domain adapters.

### 2.3 Legacy direct AI accounting has PostgreSQL branches

Source: `commercial_storage.py`, `_finish_ai_request()`, lines 2837–2913; `tests/test_postgres_integration.py`.

The legacy settlement function has a PostgreSQL branch using:
`SELECT user_id,period,reserve_kopecks,status FROM ai_requests WHERE request_id=? FOR UPDATE`.

It then updates `ai_usage` and `ai_requests` and commits through the direct storage connection.

The PostgreSQL integration test file also contains tests that:
- contend on legacy `reserve_ai_request()` for a single global quota slot;
- create and settle legacy AI request ledger rows;
- verify failed settlement/release behavior;
- verify privacy/account data deletion of AI rows through test setup or direct SQL.

These tests support the existence of legacy PostgreSQL storage behavior. They do not exercise the current `/ask` USER_DATA UoW because that application factory rejects PostgreSQL before the UoW can be created.

## 3. Exact test-coverage boundary

| Test/source | What it proves | What it does not prove |
|---|---|---|
| `tests/test_postgres_integration.py` legacy global reservation test (around lines 668–674) | Legacy direct reservation serializes one global slot in the PostgreSQL integration environment | Fence-first live AI UoW, durable invocation marker, project accounting or AI ExternalOperation |
| `tests/test_postgres_integration.py` legacy settlement tests (around lines 1041–1078) | Legacy request settlement and failure accounting work against PostgreSQL storage | Atomic coordination with Authorization Fence/revoke/close |
| `tests/test_postgres_transaction_session.py` builder tests (around lines 168–190, 352–360) | Session invokes an injected builder and rejects invalid result types | A real PostgreSQL AI capability builder or SQL lock sequence |
| `tests/test_ai_consent_uow.py` dispatch/revoke tests (around lines 160–175) | Sequential SQLite UoW authorization denies dispatch after AI consent revoke | Concurrent revoke between successful authorization commit and provider call |
| `tests/test_ai_consent_uow.py` answer-delivery tests (around lines 250–276) | Sequential SQLite checks deny delivery after consent revocation | Concurrent revoke between delivery check commit and Telegram send |
| `tests/test_user_data_uow.py` lifecycle tests (around lines 285–345) | SQLite revoke/close atomically blocks the fence and deletes user AI rows | In-flight AI invocation handoff or preserved minimum evidence for unresolved provider cost |
| `tests/test_user_data_uow.py` PostgreSQL fail-closed test (around lines 656–659) | Commercial lifecycle UoW explicitly refuses PostgreSQL without its adapter | PostgreSQL lifecycle correctness or AI UoW parity |

The legacy SQLite test `test_ai_reservations_serialize_global_quota_and_budget` uses the direct `reserve_ai_request()` function. It is not a concurrency test of the live `SQLiteUserDataAIConsentCapability.reserve_ai_request()` path used by `/ask`.

No inspected test creates a controlled interleaving with:
1. a successful live AI dispatch authorization;
2. a revoke/close transaction committing after that authorization;
3. the provider call starting afterwards;
4. settlement attempting to reconcile the potentially billable operation.

No inspected test creates the equivalent independent-connection PostgreSQL AI UoW interleaving.

## 4. Implications for readiness and implementation order

1. Do not mark the live AI `/ask` flow PostgreSQL-ready based on legacy `reserve_ai_request()` and `settle_ai_request_by_id()` integration tests.
2. Do not use the legacy settlement `FOR UPDATE` as proof that AI dispatch is fenced; it locks the request row after provider I/O and does not acquire the Authorization Fence.
3. Before PostgreSQL AI UoW work, define the concrete capability builder and its complete transaction resource graph.
4. Implement and test the SQLite AI invocation/evidence handoff first only if the owner-approved architecture chooses SQLite as the first runtime backend. Keep PostgreSQL explicitly fail-closed until parity exists.
5. Add real PostgreSQL independent-connection tests for reservation vs global budget contention, revoke vs dispatch marker, provider UNKNOWN vs lifecycle deletion, duplicate settlement, and delivery authorization vs revoke.
6. Keep the live route's provider call outside the DB transaction. The fix is a durable pre-call marker and fenced handoff, not holding database locks across network I/O.
7. Do not change the production backend setting or attempt a PostgreSQL rollout as part of this audit.

## 5. Next gate

The immediate blocker is no longer “find the PostgreSQL lock order” alone. The concrete PostgreSQL USER_DATA/AI capability adapter and its application factory wiring must first exist. Until then, a PostgreSQL wait-for graph for the live `/ask` path is not a source-backed runtime graph because that path cannot enter the PostgreSQL UoW.

This audit is documentation-only. No tests were run as part of this document; existing test code was inspected, not executed.
