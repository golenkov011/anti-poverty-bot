# G276 — WP01-C1 SQLite Session Lifecycle Test Plan and Permission Packet

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only test design; no test source or execution authorization.

## 1. Baseline and dependency

WP01-C1 adapter source exists in sqlite_transaction_session.py. G275 identified WP01-C1-R1, a narrowly scoped correction to failed-begin cleanup ownership. WP01-C1-R1 has not been explicitly approved or implemented.

This packet therefore defines a conditional test scope. Test authoring must not begin until:
1. WP01-C1-R1 is explicitly approved and implemented, or the owner explicitly directs that tests target the current uncorrected baseline;
2. a separate exact approval for test authoring is given.

Test execution is a further, separate approval and is not included here.

## 2. Proposed exact test file

Create only:
- tests/test_sqlite_transaction_session.py

Do not modify existing tests or fixtures. If the repository's current test conventions make this exact path unsuitable, stop and request a revised permission rather than editing another file.

## 3. Test-only scope

Tests should use temporary in-memory or temporary-file SQLite databases and injected fake capability builders. They must not open the production database, read environment variables, import runtime composition, call legacy storage helpers, or contact external services.

The test suite should cover:

### 3.1 Factory and connection ownership
- factory rejects non-callable dependencies;
- each factory invocation requests one connection;
- returned connection must be a sqlite3.Connection and idle;
- a non-idle returned connection is closed and rejected;
- manager/session owns one connection only; no hidden second connection.

### 3.2 Begin invariants
- foreign_keys is enabled and reads back as 1;
- write mode verifies query_only=0 and starts explicit BEGIN IMMEDIATE;
- READINESS verifies query_only=1 and starts an explicit read transaction;
- already-active connection is rejected;
- begin cannot be called twice;
- invalid read_only argument is rejected;
- injected failure during PRAGMA setup or BEGIN leaves no active transaction;
- if cleanup rollback fails, original begin failure remains primary and final close is attempted once by the manager (after R1, if approved).

### 3.3 Capability boundaries
- payment capability builder is called only for PREPARE, CLAIM, FINALIZE or RECONCILE;
- payment capabilities are rejected in read-only mode;
- readiness capability is available only in read-only mode;
- wrong capability return type is rejected;
- capabilities cannot be built twice;
- READINESS cannot obtain payment mutation capability.

### 3.4 Lifecycle and failure injection
- clean manager exit commits exactly once and closes exactly once;
- exception in caller body triggers one rollback and one close;
- capability-builder exception triggers rollback and close;
- begin failure triggers close but no manager rollback, relying on the backend begin contract;
- commit failure is never retried; verify the exact rollback/cleanup behavior against SQLite's observed transaction state;
- rollback failure is not retried and close is still attempted;
- close failure is surfaced or attached as secondary evidence without replacing the primary failure;
- repeated commit/rollback/close operations are rejected;
- session operations after close are rejected.

### 3.5 Read-only enforcement
- direct SQL mutation attempted through the readiness capability's underlying query path is rejected by SQLite query_only;
- read queries remain available;
- READINESS cannot execute DDL or DML through its permitted capability surface.

## 4. Important test design constraints

- Do not use real production BOT_TOKEN, DATABASE_URL or other secrets.
- Do not assert only internal booleans; verify SQLite's actual in_transaction and PRAGMA state where relevant.
- Use deterministic failure injection, not timing sleeps.
- Do not claim two-session concurrency or PostgreSQL parity from these SQLite lifecycle tests.
- Do not test repository persistence because no concrete domain repositories/schema are included in WP01-C1.
- Avoid exposing a raw connection to application handlers; tests may inspect the private adapter fixture only.
- Any test requiring a production module, runtime wiring, environment configuration or external provider is out of scope.

## 5. Separate approvals requested

### WP01-C1-T1 — test authoring only
Authorize creation of the single new file tests/test_sqlite_transaction_session.py with the coverage in sections 2–4. No existing source/test files may be modified. No tests may be executed. No compile, lint, DB, Neon, Actions, Telegram/provider, production, deployment, merge or PR workflow action is authorized.

### WP01-C1-T2 — test execution only
Not requested for approval in this packet. After T1 is implemented and read back, a separate packet will specify the exact command, selected test file, environment isolation and expected side effects for owner approval.

## 6. Out-of-scope work

This packet does not authorize:
- implementation of WP01-C1-R1;
- changes to sqlite_transaction_session.py or any other source file;
- edits to existing test files or fixtures;
- running tests, compile, lint or application startup;
- domain repositories, schema, DDL, migrations, backfill or database access;
- Neon, GitHub Actions, Telegram/provider or external network calls;
- runtime composition, production configuration, restart or deployment;
- merge, retarget, close or other PR workflow changes.

## 7. Owner response required

The immediate pending decision remains **WP01-C1-R1** from G275. Separately, after that correction is implemented, the owner may approve **WP01-C1-T1 test authoring only**. A general “continue” does not grant either permission.
