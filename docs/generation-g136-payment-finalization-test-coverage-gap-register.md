# G136 — Payment event finalization test coverage gap register

Date: 2026-12-23

## Scope and evidence

This is a documentation-only continuation of the approved payment finalization work.

Reviewed:
- `commercial_storage.py`, blob SHA `a46396402494e11865563673a5ba09e2e08d9f94`
- `tests/test_payment_event_finalization.py`, blob SHA `2121912dd33e10a4405869e21e9a846b206ac290`

The focused test file currently contains six tests:
1. exact first payment and entitlement can be finalized;
2. already-processed event is idempotent;
3. missing paid payment prevents finalization;
4. mismatched intent prevents finalization;
5. mismatched subscription chain prevents finalization;
6. conflicting Telegram event identity prevents finalization.

No source or test files were changed. No tests, compile, Actions, database operations, Telegram API calls, production operations, deployment, merge or PR workflow changes were performed.

## Additional test cases required before acceptance

| ID | Scenario | Expected invariant |
|---|---|---|
| G136-01 | Exact subsequent recurring payment | Event finalizes only after the renewal payment, active subscription and same chain are committed consistently. |
| G136-02 | Earlier event finalized after a later renewal has advanced the same chain | Earlier event may finalize only when the latest charge is a verified later paid payment in the same user/payload chain and chain expiry is later. |
| G136-03 | Latest charge has no matching paid payment row | Earlier event remains unprocessed. |
| G136-04 | Event currency is not XTR | Event remains unprocessed. |
| G136-05 | Event is not recurring or first-recurring flag is unknown | Event remains unprocessed. |
| G136-06 | Event expiry is absent or later than chain expiry | Event remains unprocessed. |
| G136-07 | Chain is inactive, duplicated for user+payload, or initial charge differs | Event remains unprocessed. |
| G136-08 | Subscription expiry differs from chain expiry | Event remains unprocessed. |
| G136-09 | Payment plan differs from intent/chain plan | Event remains unprocessed. |
| G136-10 | Refund terminal transition has already marked the event processed | Refund handling remains compatible; no active entitlement is recreated and no false failure is reported. |
| G136-11 | Two concurrent finalization attempts for the same event | At most one transition occurs; both callers observe a consistent terminal result. |
| G136-12 | Storage failure before finalization commit | No partial processed status is persisted; retry can safely reconcile. |
| G136-13 | SQLite and PostgreSQL adapter parity | Locking, row counts, conditional update and timestamp handling have equivalent observable outcomes. |

## Static observations

- The finalizer's helper requires a paid payment, paid intent, active subscription and one matching active chain.
- Refund finalization is a separate terminal path in `mark_payment_refunded`; it can mark the corresponding inbox event processed after refund confirmation. This behavior must be explicitly preserved by regression tests.
- The current test fixture selects SQLite. It does not prove PostgreSQL locking or transaction behavior.
- The current six tests do not exercise renewals, a chain advanced beyond the event being finalized, refund terminal handling, concurrency, or injected storage failures.

These are coverage gaps, not assertions that those paths are defective.

## Acceptance rule

The payment finalization patch remains **implemented, statically reviewed, and runtime-unverified** until:
- focused tests pass on an isolated SQLite test database;
- the PostgreSQL-specific locking/parity cases pass against the isolated Neon test branch;
- failure-injection and concurrency checks pass;
- no production secrets, production database, or live Telegram payment flow are used.

At original G136 creation, no new tests were added. The follow-up above records the later test-authoring commit; test execution remains subject to explicit user authorization and the existing date/Actions restrictions.

## Permission boundary

This register does not authorize:
- running tests, compile, CI or GitHub Actions;
- changing source outside the specifically approved payment patch;
- database schema, test-branch state, or production changes;
- Telegram API calls, live payments, deployment, merge or PR workflow changes;
- paid services or billing changes.

## G136 follow-up — focused tests prepared (2026-12-23)

The focused test file `tests/test_payment_event_finalization.py` was extended on the same integration branch. The following cases now have test code, but **none of these tests has been executed**:

- G136-01: exact subsequent recurring payment can be finalized.
- G136-02: an earlier first-payment event can be finalized after a later renewal advances the same subscription chain.
- G136-10: confirmed refund is a terminal inbox outcome; the event becomes processed while the refunded subscription is cancelled.
- Additional safeguard: refunding an older charge does not cancel a newer active entitlement; the latest charge remains paid and access remains active.

The original six focused tests remain present. This changes the evidence state from “test not authored” to “test authored, execution pending” for the cases above only. It does not establish that the tests pass, that PostgreSQL behavior matches SQLite, or that concurrency/rollback behavior is correct.

At original G136 creation, the following cases had not yet been authored: missing latest payment row; non-XTR currency; non-recurring/unknown recurring flag; missing or later expiry; inactive/duplicate/mismatched chain variants; subscription/chain expiry mismatch; plan mismatch; concurrent finalization; storage failure before commit; SQLite/PostgreSQL parity. The follow-up below records the subset subsequently added.

No test execution, compile, GitHub Actions, database access, schema change, Telegram API call, production operation, deployment, merge, or PR workflow change was performed.

## G136 follow-up — negative evidence cases prepared (2026-12-23)

The focused test file now also contains negative-path coverage for:
- non-XTR event currency;
- non-recurring event metadata;
- unknown/missing first-recurring flag;
- missing event expiry;
- event expiry later than the subscription chain;
- missing latest paid payment referenced by the chain;
- payment plan mismatch against the paid intent/subscription evidence.

The invalid metadata checks are parameterized, producing four separate test cases. Together with the previously documented renewal/refund additions, the focused file now contains 17 test cases by authored scenario count (including parameterized variants). This is a source-level count only; no test has been executed.

The remaining gaps are primarily PostgreSQL parity/locking, concurrent finalization, transaction failure/rollback injection, duplicate or inactive chain variants, and more exhaustive chain/subscription expiry and plan mismatch permutations. A future test review should also verify fixture assumptions and schema constraints before execution.

No source production module was changed in this follow-up. No tests, compile, GitHub Actions, database access, schema changes, Telegram API calls, production operations, deployment, merge, or PR workflow changes were performed.

## G136 follow-up — duplicate-chain and rollback cases prepared (2026-12-23)

Two further isolated SQLite test scenarios have been authored in `tests/test_payment_event_finalization.py`:

- A duplicate subscription-chain row for the same user and invoice payload must prevent inbox finalization.
- An injected database write failure immediately before the final `processed` status update must leave the durable inbox event in `received` after the connection closes and rolls back.

These are authored assertions only. The rollback behavior is inferred from the storage transaction lifecycle and must be confirmed by execution; no test has been run. The duplicate-chain case uses a second row with a distinct primary key but identical user/payload identity to exercise the finalizer's exact-one-chain guard.

The focused suite now has 16 test functions, including one parameterized function with four metadata cases (19 individual test outcomes when those parameter cases are expanded). This is an authored-source count, not a pass count.

Remaining major evidence gaps: concurrent finalization under two independent connections; PostgreSQL row-lock and transaction parity; failures during commit/connection loss; inactive-chain and subscription/chain expiry mismatch permutations; and a clean isolated test run. No production source modules were modified.

No tests, compile, Actions, database service access, schema changes, Telegram API calls, production operations, deployment, merge, or PR workflow changes were performed.

## G136 follow-up — concurrent finalization case prepared (2026-12-23)

A further SQLite test now starts two independent finalizer calls concurrently using a thread barrier. Both calls must return success, while the single durable inbox event ends in `processed`. Each call opens its own storage connection through the normal `get_db()` path; the test is intended to exercise the per-user payment lock and idempotent terminal state rather than share one connection.

The focused suite now has 17 test functions, including one parameterized function with four metadata cases (20 individual test outcomes when expanded). This is only an authored-source count. The concurrency test has not been executed and does not establish PostgreSQL behavior.

PostgreSQL locking and parity still require a separately authorized isolated test run against the designated Neon test branch. No tests, compile, Actions, database service access, schema changes, Telegram API calls, production operations, deployment, merge, or PR workflow changes were performed.

## G136 PostgreSQL parity protocol — static preparation only (2026-12-23)

The current focused fixture is deliberately SQLite-only: it sets `STORAGE_BACKEND=sqlite`, redirects `storage.DB_PATH` to a per-test temporary file, and initializes the common plus commercial schema. It must not be described as PostgreSQL coverage.

Before a PostgreSQL test run is authorized, the runner must:

1. Use only the dedicated Neon test branch `antibednost-test-2026-12-21`; never production.
2. Obtain `DATABASE_URL` from the protected `POSTGRES_TEST_DATABASE_URL` environment variable without printing it or embedding it in logs.
3. Set `STORAGE_BACKEND=postgres` for the test process and confirm the resolved database identity/host is the designated test endpoint before any DDL or writes.
4. Ensure the test schema is isolated from other test runs; do not run the existing `init_db()` / `init_commercial_db()` initializers against a shared schema until their full DDL/backfill effects have been reviewed for that test branch.
5. Exercise exact first-payment finalization, already-processed idempotency, invalid/missing evidence rejection, later-renewal ordering, refund terminal compatibility, duplicate chain rejection, and two independent concurrent finalizer connections.
6. Verify that one concurrent call performs the transition and the other observes the committed terminal state; neither call may produce duplicate entitlement or inconsistent event state.
7. Inject a transaction failure before the final status update and verify no partial status/review update remains. Separately test connection/commit failure because a failure after the server commits can have an ambiguous client outcome.
8. Record backend, isolated schema identity, test command, case identifiers, result, and sanitized error summary. Never record the connection string.

Static compatibility notes:
- `storage._execute()` converts `?` placeholders to PostgreSQL `%s`; the finalizer's current statements use parameter placeholders in a form supported by that adapter.
- PostgreSQL finalization appends `FOR UPDATE` to the per-user lock-row select; SQLite relies on its write transaction/locking behavior. These are different locking mechanisms, so a SQLite concurrency result cannot establish PostgreSQL serialization.
- `storage.get_db()` closes connections in `finally` and does not auto-commit. The finalizer explicitly commits successful transitions; an exception before commit should be rolled back on connection close, but this remains unverified until the isolated failure-injection case runs.
- The current concurrency test uses two worker threads and the normal connection factory, but it is still SQLite-only because the fixture forces that backend.

No PostgreSQL test fixture was added in this step: safely initializing or cleaning a shared Neon test schema requires a separately reviewed isolation/reset contract. No database was contacted and no test, compile, Actions, deployment, or production operation was run.

## G136 follow-up — inactive and inconsistent chain cases prepared (2026-12-23)

Two additional negative cases were authored:
- a chain moved to `review_required` must not support inbox finalization;
- a subscription expiry that differs from its chain expiry must not support finalization.

The focused suite now has 19 test functions, including one parameterized function with four metadata cases (22 individual test outcomes when expanded). This remains an authored-source count only. No tests have been run.

## G136 follow-up — latest-renewal evidence strengthened (2026-12-23)

A static review found one narrow gap in the "earlier inbox event after a later renewal" path: the finalizer checked that the latest charge had a paid row for the same user and payload, and that its timestamp was later, but did not re-check the latest row's plan, currency, and amount against the verified payment and chain.

Within the previously approved payment-finalization patch scope, this was tightened:
- the latest payment row is now fetched by exact `last_charge_id`;
- user, payload, plan, currency, amount, and paid status must all match the event's verified entitlement before an older event can be finalized;
- a focused regression case corrupts the later renewal amount and expects the earlier event to remain `received`.

Files changed: `commercial_storage.py` and `tests/test_payment_event_finalization.py` only. Both were fetched back from the target branch after writing. The focused suite now has 20 test functions, including one parameterized function with four metadata cases (23 individual outcomes when expanded). This is an authored-source count only.

No test, compile, Actions, database service, schema, Telegram API, production, deployment, merge, or PR workflow operation was performed. The new source guard is implemented but remains unverified until the separately authorized test stage.

### Test matrix refinement — latest renewal identity variants (2026-12-23)

The latest-renewal regression test is now parameterized across six independently corrupted fields: `user_id`, `payload`, `plan`, `currency`, `amount`, and `status`. Each variant must leave the earlier inbox event in `received`. The test uses a fixed SQL statement map rather than interpolating a field name into SQL.

The file currently contains 20 test functions. With the four invalid Telegram metadata variants and six latest-payment identity variants expanded, the authored matrix contains 28 individual test outcomes. These are not executed or passing outcomes.

