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

The source-of-truth SQLite DDL and existing commercial-storage PostgreSQL-compatible SQL use a dedicated `payment_user_locks` table. The PostgreSQL adapter now follows that contract:
1. `INSERT INTO payment_user_locks (user_id) VALUES (%s) ON CONFLICT (user_id) DO NOTHING`;
2. `SELECT user_id FROM payment_user_locks WHERE user_id=%s FOR UPDATE`;
3. set the shared lock-order state only after the exact row is returned.

The fence must already be locked for the same user. The payment lock row is persistent and is not deleted as part of ordinary operations. This is the established lock protocol, not a substitute lock on the Authorization Fence row.

The PostgreSQL schema artifact for this table is not yet present. The adapter therefore remains source-only and is not runtime-wired. The table mapping is recorded separately in G425; no DDL or migration was authored or executed.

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

Eleven test functions (14 cases including parameterized invalid IDs) cover:
- fence-first payment lock requirement;
- idempotent lock-row creation, exact payment-row lock SQL and lock-order state;
- missing payment-lock row fail-closed behavior;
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
