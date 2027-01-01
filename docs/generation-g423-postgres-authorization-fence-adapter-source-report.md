# G423 — PostgreSQL Authorization Fence adapter source slice

Date: 2027-01-02
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Scope: source-only Authorization Fence adapter and fake-driver tests.

## 1. Scope and authority

Implemented the first PostgreSQL Authorization Fence adapter slice within the owner's approval for WP-2..WP-4.

This slice is limited to:
- one transaction-scoped PostgreSQL lock-order state object;
- one adapter implementing the existing AuthorizationFenceCapability protocol;
- fake-driver tests for lock, snapshot, transition, ownership and fail-closed behavior.

It does not implement a PostgreSQL capability builder or expose the adapter through application runtime. It does not complete USER_DATA composition.

## 2. Source changes

New files:
- `postgres_authorization_fence.py`
- `tests/test_postgres_authorization_fence.py`

The adapter:
- requires an already active owning psycopg transaction;
- uses the injected connection and never owns connection or transaction lifecycle;
- locks only the exact existing user's fence row with `SELECT ... FOR UPDATE`;
- fails closed when the row is absent and never inserts/bootstrap-seeds a fence;
- accepts only positive integer user IDs;
- rejects cross-user fence acquisition in one transaction;
- requires the same-user fence lock before snapshot reads and transitions;
- validates persisted state through the existing domain record type;
- applies the existing domain compare-and-swap transition rules;
- uses PostgreSQL-native BOOLEAN values and parameterized `%s` placeholders;
- updates with expected authorization version and `RETURNING`, checking one affected row and the returned persisted state;
- updates shared transaction lock-order state only after a successful operation.

## 3. Tests authored

The fake-driver suite contains 11 test functions (14 cases including parameterized invalid-user cases), covering:
- exact-user `FOR UPDATE` and lock-order state;
- missing-row fail-closed behavior without insert;
- invalid user IDs;
- single-user fence ownership within a transaction;
- fence-first snapshot access;
- expected-version transition and `RETURNING`;
- stale compare-and-swap rejection;
- transition without a prior fence lock;
- malformed persisted state;
- active-transaction requirement;
- cross-user snapshot rejection.

These tests are authored but have not been executed. No test-pass claim is made.

## 4. Dependency and integration boundary

The adapter is not yet integrated into a PostgreSQL capability builder or runtime manager. This is intentional.

G422's later dependency order requires the shared fence/lock-order foundation before the PostgreSQL ExternalOperation repository, payment capability family, subscription capabilities, refund capabilities and finally the indivisible ten-part USER_DATA capability set. A partial USER_DATA builder is prohibited.

The G387 migration/bootstrap/readiness work remains separate. No target database or schema has been approved or inspected. The adapter must not be exposed through production or test runtime until its full composed capability set and integration gates are complete.

## 5. Verification and non-actions

- New source and test files were read back from GitHub after commit.
- No local pytest/compile run was possible in the current repository access environment.
- No GitHub Actions workflow was started.
- No Neon or PostgreSQL connection was opened.
- No SQL/DDL was executed and no migration was applied.
- No database, role, grant, schema, runtime configuration or environment variable was changed.
- SQLite remains the only approved runtime path.
- No merge, PR, backend switch, payment enablement or deployment was performed.

## 6. Next implementation boundary

Continue in G422 dependency order. The next prerequisite is the PostgreSQL ExternalOperation repository and its identity-alias/audit behavior, which is outside the currently approved WP-2..WP-4 slice. USER_DATA adapter implementation remains blocked until that dependency and the other required payment/subscription capabilities are implemented and reviewed.

The current adapter is a source-level foundation only, not evidence that PostgreSQL is production-ready.
