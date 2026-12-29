# G412 — Admin payment-event reconciliation implementation report

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: b1ab64de1d485bffc4a9afbf84b8e83011760dac
Approval: `docs/generation-g411a-owner-approval-record-h-source.md`
Status: SOURCE-ONLY IMPLEMENTATION COMPLETE; FOCUSED TESTS AUTHORED BUT NOT EXECUTED; NOT APPROVED FOR POSTGRESQL OR PRODUCTION USE.

## 1. Owner-approved scope

G411 H-SOURCE was explicitly approved. G412 implements only the administrative action:

`/payment_event_reconcile TELEGRAM_CHARGE_ID`

The action may mark an existing Telegram payment inbox event as processed only when exact evidence proves that the matching paid entitlement already exists.

It must not create, extend, restore or otherwise mutate payment or subscription entitlement.

## 2. Implementation summary

### 2.1 Shared evidence verifier

Added `payment_entitlement_evidence.py` with a read-only verifier that uses a caller-supplied SQL execution function and never owns a connection or transaction.

The verifier checks:
- exact payment identity and `paid` status;
- exact invoice intent identity and `paid` status;
- any existing review row's identity;
- active subscription and its original/latest charge identity;
- exactly one matching active subscription chain;
- plan, currency, amount and expiry consistency;
- correct first-recurring versus renewal identity;
- when a later renewal has advanced the same chain, the exact latest paid payment and later expiry.

Evidence is classified as `VERIFIED`, `NOT_VERIFIED` or `CONFLICT`. The extracted predicate preserves the previous proof conditions while distinguishing absent/insufficient evidence from contradictory records. Malformed timestamps now fail closed as `NOT_VERIFIED`.

The old storage compatibility predicate now delegates to this shared verifier. The existing legacy storage reconciliation function remains present; it was not silently deleted as part of this slice.

### 2.2 Typed payment capability

Extended `PaymentSettlementCapability` with:

`mark_payment_event_processed_from_existing_entitlement(...)`

Added/used typed outcomes:
- `PROCESSED`
- `ALREADY_PROCESSED`
- `NOT_FOUND`
- `NOT_RECONCILABLE`
- `CONFLICT`
- `FENCE_BLOCKED`

The SQLite implementation:
1. validates the exact bounded charge ID and positive user ID;
2. requires the same-user Authorization Fence and payment lock to have been acquired in that order;
3. rejects blocked fences;
4. re-reads the exact event and confirms its owner inside the transaction;
5. checks review-row identity and valid status transitions;
6. proves the existing paid entitlement through the shared verifier;
7. resolves a matching `needs_review` row, if present;
8. changes the inbox event to `processed` using compare-and-set;
9. performs both status changes in the same caller-owned transaction.

The legacy `needs_review` event without a corresponding review row remains eligible only when all other exact entitlement evidence passes. This preserves the explicitly documented compatibility case.

### 2.3 Service boundary and backend safety

Added `reconcile_telegram_payment_event_as_processed` to `payment_confirmation_service.py`.

The service:
- validates the charge ID before storage access;
- fails closed for non-SQLite before even performing the initial event read;
- uses the initial read only to identify the candidate owner;
- opens the existing FINALIZE payment UoW;
- acquires Authorization Fence first;
- returns `FENCE_BLOCKED` without proceeding when the fence is blocked;
- acquires payment scope second;
- delegates to the typed capability, which re-reads and validates the owner and evidence under the same transaction.

A missing fence raises the existing `AuthorizationFenceConflict`; it does not create a replacement fence or mutate the event.

The initial owner read is deliberately not treated as proof. A regression test changes that hint to a different user and verifies that the fenced capability rejects it.

### 2.4 Telegram handler

Updated `commercial.py::admin_reconcile_payment_event`:
- retains the existing `ADMIN_TELEGRAM_ID` allow-list;
- calls the typed service rather than the direct-storage reconciliation helper;
- gives distinct messages for processed, already processed, not found, insufficient evidence, conflict and blocked fence;
- reports exceptions/unknown outcomes as unconfirmed and directs the administrator to inspect `/payment_events`;
- never reports an uncertain transaction as successful.

No Telegram provider API is called by this action.

## 3. Safety review

Static review confirms the new capability writes only:
- `confirmed_payment_reviews.status/resolved_at`, when a matching `needs_review` row exists;
- `telegram_payment_events.status/failure_reason/processed_at`.

It does not insert or update:
- `payments`;
- `payment_intents`;
- `subscriptions`;
- `telegram_subscription_chains`.

The positive-path test snapshots payment, intent, subscription and chain rows and asserts they remain unchanged. Other tests cover rollback of the review resolution when the inbox transition fails.

The SQLite transaction session uses `BEGIN IMMEDIATE`; the operation is executed through one caller-owned UoW. The capability also checks the explicit fence-before-payment lock order, rather than relying only on comments in the service.

## 4. Tests authored

### Service and capability tests

`tests/test_payment_confirmation_service.py` now contains 17 focused reconciliation tests, including:
- exact existing entitlement;
- no entitlement mutation, including the payment intent;
- atomic resolution of a matching review row;
- legacy review event without a review row;
- idempotent already-processed event;
- PostgreSQL rejected before any storage read;
- missing event and insufficient evidence;
- refunded and refund-pending payment refusal;
- review identity/status conflicts;
- blocked and missing Authorization Fence;
- stale initial owner hint rejected by the transactional re-read;
- rollback if the event transition fails;
- earlier event reconciled after a later renewal;
- concurrent duplicate calls result in one `PROCESSED` and one `ALREADY_PROCESSED`.

### Handler tests

`tests/test_commercial_handlers.py` contains three focused test functions:
- administrator-only access and no entitlement grant;
- accurate messages for typed outcomes (parameterized);
- unknown result is never reported as success.

**Execution status:** these tests were authored but were not executed. No passing pytest result is claimed. GitHub Actions minutes were previously exhausted with restoration expected on 2027-01-01; no local repository checkout is available in this work session. The source and test files were fetched again from the active branch for static review only.

## 5. Final review correction

The first implementation version checked the backend restriction only when opening the transaction manager, after the service's initial event read. Static review found that a PostgreSQL-configured environment could therefore perform a read before failing closed.

G412 corrected this:
- introduced one shared `_require_sqlite_payment_backend()` guard;
- calls it before the first event read;
- reuses it in the connection factory;
- added a test that asserts the event reader is never called for PostgreSQL.

This correction was developed test-first: the regression test was committed before the code fix.

A further test asserts that a stale/wrong owner from the preliminary read cannot redirect the transactional operation, and the positive-path test explicitly snapshots the payment intent as well as the payment/subscription/chain rows.

## 6. Remaining limitations

- No PostgreSQL implementation of the new capability exists. The service intentionally fails closed before PostgreSQL reads.
- Tests have not been executed; static inspection is not a substitute for pytest.
- The legacy `commercial_storage.reconcile_payment_event_as_processed` function remains in the codebase. The current administrator handler routes through the new fenced service. A complete repository-wide caller inventory is still required before deciding whether the legacy function can be removed.
- The existing review table is not an immutable recovery-request audit ledger. G405/G406 API and worker are still design-only.
- No separate typed `STORAGE_OUTCOME_UNKNOWN` enum member was added. Exceptions from transaction/commit failure are caught by the handler and reported as unconfirmed, never as success.

## 7. Explicit non-actions

No SQL/DDL, schema migration, manifest, database or Neon operation was created or executed. No PostgreSQL adapter, role, grant, credential, API, worker, queue or service endpoint was created. No production data was read or modified. No payment, refund, cancellation, entitlement activation, Telegram provider call, payment flag, runtime setting, PR, merge, release or deployment was performed.

G411 H-SOURCE does not add this action to the G405 recovery API request-kind allow-list.

## 8. Result and next gate

The approved source-only H-SOURCE slice is implemented and statically reviewed. It is not yet runtime-verified and is not deployable on PostgreSQL.

The next safe engineering gate is to run the focused and full pytest suites when test execution is available, then address any failures before considering further work. PostgreSQL adapter parity and production activation require separate scopes and approvals.
