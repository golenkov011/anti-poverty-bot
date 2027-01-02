# G507 — PostgreSQL review-only payment-event capability source report

Date: 2027-01-02
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Scope: review-only T2 transition from a durable Telegram payment receipt to operator review.

## 1. Result

Added `PostgresPaymentEventReviewCapability` in `postgres_payment_event_review_capabilities.py`.

This is a narrow review-only adapter slice. It does not claim conformance to the complete `PaymentSettlementCapability` protocol, does not settle a payment, does not create a `payments` entitlement record, and does not change subscriptions or premium plans.

## 2. Preserved source contract

The adapter follows the SQLite `record_admin_payment_event_review` contract:
- requires an active caller-owned transaction and matching Authorization Fence/payment lock for the exact user;
- permits the review-only transition even when the fence blocks dispatch, matching the explicit `allow_blocked=True` source path;
- rejects missing events, foreign event/payment ownership, refunded payments, processed events and non-reviewable states with the existing typed statuses;
- compares the immutable review identity before reusing an existing review;
- inserts a `confirmed_payment_reviews` row and changes the matching `telegram_payment_events` row to `needs_review` in the same transaction;
- uses a status/user compare-and-swap predicate and requires exactly one affected row;
- never creates or mutates payment, subscription or entitlement evidence.

The PostgreSQL mapping retains INTEGER flags for `confirmed_payment_reviews.is_recurring` and nullable `is_first_recurring`, converting native BOOLEAN values from `telegram_payment_events` to 0/1/NULL explicitly.

## 3. Tests authored

Added `tests/test_postgres_payment_event_review_capabilities.py` with 14 focused fake-driver test functions. Coverage includes blocked-fence review permission, not-found/ownership/refund/processed states, exact duplicate identity, reuse of an existing review, invalid state, CAS failure, lock ownership, active transaction and validation before SQL.

Tests have not been executed. No pass count is claimed.

## 4. Composition and readiness boundary

The adapter is not yet exposed by a PostgreSQL builder or session composition. It is not a complete settlement adapter and must not be used as a substitute for the full payment-settlement state machine. The payment inbox/review/settlement family remains unavailable in PostgreSQL runtime until the full purpose-bound capability set, schema artifact and PG17 integration evidence exist.

## 5. Non-actions

- No executable DDL, migration, grants or role changes.
- No Neon or live PostgreSQL connection.
- No payment/provider/Telegram calls.
- No GitHub Actions run and no local pytest/compile run.
- No runtime wiring, SQLite changes, merge, PR or deployment.

## 6. Verdict

The review-only event transition now has a PostgreSQL source adapter and focused fake-driver regression tests. It preserves the existing review-only boundary and remains source-only, uncomposed and not production-ready.
