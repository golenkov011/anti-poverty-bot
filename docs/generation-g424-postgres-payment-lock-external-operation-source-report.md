# G424 — PostgreSQL payment lock and Payment ExternalOperation adapter source slice

Date: 2027-01-02
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Scope: source-only payment-scope lock and PAYMENT-domain ExternalOperation adapter.

## 1. Scope

This slice implements the next dependency after the Authorization Fence source adapter:
- payment-scope serialization within the same caller-owned PostgreSQL transaction;
- the narrow PAYMENT-domain ExternalOperation capability required by Payment UoWs;
- focused fake-driver tests.

It does not implement a PostgreSQL capability builder, payment intent, payment inbox, settlement, refund, subscription or USER_DATA adapters. No runtime is wired to these classes.

## 2. Locking decision

The approved PostgreSQL schema mapping currently contains no separate payment-lock table. This slice therefore uses the existing user's Authorization Fence row as the per-user serialization anchor and re-acquires that exact row with `SELECT ... FOR UPDATE` after the fence capability has locked it.

This preserves:
- fence-first ordering;
- same-user ownership;
- serialization of concurrent operations for one user;
- independent progress for different users;
- no new schema object or migration requirement.

This is an implementation decision for source-level review, not a claim that database concurrency behavior has been integration-tested. If later reviewed schema work introduces a dedicated payment-scope row, that would require a separately versioned design and migration.

## 3. Payment ExternalOperation behavior

New file: `postgres_payment_capabilities.py`.

The PAYMENT-only adapter:
- uses the caller's active psycopg transaction and shared lock-order object;
- requires the same user's fence and payment lock before operation reads or writes;
- maps PostgreSQL native UUID values to/from the existing domain UUID types;
- preserves TEXT UTC timestamps with microseconds and trailing Z;
- resolves versioned HMAC aliases without storing raw provider/Telegram references;
- uses `INSERT ... ON CONFLICT DO NOTHING` followed by exact owner verification for aliases; aliases are never remapped;
- prepares idempotently for the same identity and fingerprint only;
- rejects alias sets resolving to multiple operations, fingerprint mismatch, workflow mismatch and operation ID reuse;
- appends audit events in the same transaction and treats duplicate event IDs as idempotent only when every stored field matches;
- uses exact status/fencing-version/lease-token compare-and-swap predicates and checks affected-row count;
- preserves the distinction between CLAIMED release with proof, RUNNING expiry to UNKNOWN, and verifier-backed reconciliation;
- never owns connection/transaction lifecycle or performs provider calls.

The adapter intentionally implements the narrow `PaymentExternalOperationCapability` protocol, not the broad PRODUCT/OPERATIONAL repository or notification outbox surface.

## 4. Tests authored

New file: `tests/test_postgres_payment_capabilities.py`.

Ten test functions (13 cases including parameterized invalid IDs) cover:
- fence-first payment lock requirement;
- same-user row-lock SQL and lock-order state;
- invalid user IDs;
- cross-user lock rejection;
- operation access blocked before payment lock;
- native UUID parameter use;
- atomic operation/alias/audit preparation;
- rejection of a foreign-user alias before SQL;
- narrow runtime protocol conformance.

The tests are authored but have not been executed. No pass count is claimed.

## 5. Verification and non-actions

- New source and test files were fetched back from GitHub after commit.
- No local pytest/compile run was possible in the current repository access environment.
- No GitHub Actions workflow was started.
- No Neon or live PostgreSQL connection was opened.
- No DDL, migration, role, grant, database object or schema fingerprint was changed.
- No production backend/configuration was changed.
- SQLite remains the only approved runtime backend.
- No PR, merge or deployment was performed.

## 6. Remaining G422 work

The following payment-family capabilities remain absent from PostgreSQL:
1. payment inbox event receipt and review;
2. payment intent reservation and checkout claim;
3. payment settlement and premium-plan activation;
4. refund lifecycle;
5. subscription-update inbox and application;
6. subscription cancellation and reconciliation.

After the shared payment/fence/ExternalOperation foundations, continue in dependency order with payment intent/inbox/settlement, then subscription and refund paths, and only then the complete ten-part USER_DATA adapter family as required by the current G422 audit.

No partial PostgreSQL builder may expose incomplete capability sets. The SQLite runtime remains unchanged until all required parity and integration gates are met.
