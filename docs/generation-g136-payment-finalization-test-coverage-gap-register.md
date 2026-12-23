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

