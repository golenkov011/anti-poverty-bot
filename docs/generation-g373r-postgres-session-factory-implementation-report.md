# G373-R — PostgreSQL transaction session/factory implementation report

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Implementation base: 64328adf692d6910a7225884b379086c3b36c3c0
Implementation HEAD: e181344c5f8593220a8d93fae8d5df1fca73b8bc
Type: source-only implementation record and static review.

## 1. Scope

Implemented only the G373 PostgreSQL session/factory slice previously approved by the owner.

New files:
- `postgres_transaction_session.py`
- `tests/test_postgres_transaction_session.py`

No existing application source, transaction protocol, SQLite adapter, dependency manifest, runtime configuration, or deployment workflow was changed.

## 2. Implemented behavior

The new module:
- receives an injected connection factory and capability builder;
- creates one psycopg 3 connection per factory invocation;
- rejects non-psycopg objects and connections that are not idle;
- closes a returned connection when factory configuration fails;
- configures `autocommit=True` and `dict_row`;
- executes only fixed `BEGIN` or `BEGIN READ ONLY` statements;
- checks transaction status before and after begin;
- enforces one begin attempt and one capability-build attempt;
- exposes the existing backend-neutral session methods;
- restricts capability construction by transaction mode and purpose;
- requires the exact complete `UserDataCapabilitySet` type for USER_DATA;
- treats commit failure as `PostgresCommitOutcomeUnknown` and never retries commit;
- attempts rollback at most once and close exactly once;
- normalizes driver errors without exposing raw provider text.

No PostgreSQL domain adapters, connection composition root, runtime wiring, schema inspection, readiness query, or database access were added.

## 3. Focused test inventory

28 fake-driver unit test functions are present in `tests/test_postgres_transaction_session.py`.

Coverage includes:
- factory dependency validation, fresh connection ownership, idle-state rejection and configuration;
- no SQL/schema access during factory creation;
- named row factory configuration;
- explicit read-only/write transaction start;
- invalid/repeated begin and begin failure both before and after server-side transaction start;
- transaction-mode and one-shot capability guards;
- exact USER_DATA result type and failed builder behavior;
- commit success, unknown commit outcome and no retry;
- rollback/close one-shot behavior and sanitized failures;
- no public raw connection property;
- read-only readiness capability separation.

These tests are authored but have not been executed. They must not be described as passing.

## 4. Static review corrections made

During source review:
1. Factory configuration cleanup was widened to catch process-control exceptions only for cleanup, then re-raise the original exception unchanged. Ordinary driver exceptions remain normalized.
2. Added a test where the fake server enters INTRANS and then raises during BEGIN; the session must roll back before returning the begin failure.
3. Rechecked purpose allow-list parity against the SQLite reference implementation.
4. Rechecked that the module has no environment/DSN lookup, storage/SQLite import, application runtime wiring, or SQL outside the two fixed BEGIN statements.

## 5. Repository verification

GitHub branch HEAD:
`e181344c5f8593220a8d93fae8d5df1fca73b8bc`

Compared with implementation base:
- ahead: 13 commits (includes prior branch history after the recorded base);
- behind: 0;
- changed paths: exactly the two new files listed above.

The source file and test file are present at the recorded HEAD. The existing `requirements.txt` already declares `psycopg[binary]>=3.2,<4`; no dependency change was needed.

## 6. Verification limits and non-actions

- No pytest, compile, type-check, or GitHub Actions run.
- GitHub Actions quota remains unavailable until its scheduled reset unless independently restored.
- No PostgreSQL connection or database target was opened.
- No Neon, Infrlo, production, Telegram, or external provider was accessed.
- No SQL/DDL/migration, schema bootstrap, or migration runner was authored or executed.
- No PostgreSQL USER_DATA adapter was implemented.
- No application runtime wiring, backend switch, payment enablement, merge, PR, or deployment was performed.

## 7. Next dependency gate

G372-A specifies that the next dependency is the exact PostgreSQL schema artifact and constraint/index matrix. This is separate from the completed G373 session/factory slice.

Before implementation of any USER_DATA adapter, the PostgreSQL Authorization Fence schema must be specified in PostgreSQL-native terms and the migration/bootstrap contract must be reviewed. The current source-declared PostgreSQL schema is incomplete for USER_DATA because it lacks the PostgreSQL `user_authorization_fences` table.

The next proposed work package is a source-only PostgreSQL schema/migration artifact draft and focused static/contract tests, subject to explicit owner approval. It must not connect to a database, inspect Neon/Infrlo, apply migrations, seed users, add a migration runner, or wire runtime.

PostgreSQL USER_DATA remains fail-closed and not production-ready.
