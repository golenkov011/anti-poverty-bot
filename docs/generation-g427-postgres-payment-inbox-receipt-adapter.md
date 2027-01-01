# G427 — PostgreSQL Telegram payment inbox receipt adapter

Date: 2027-01-02
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Scope: source-only T1 payment event receipt capability and fake-driver regression tests.

## 1. Contract

Implements the narrow `PaymentEventCapability` protocol from `transaction_uow.py`:
- `record_event(...)` inserts a durable Telegram payment receipt if absent;
- duplicate charge IDs are accepted only when every immutable field matches;
- `get_event_status(charge_id)` returns only the stored receipt status.

This capability deliberately has no Authorization Fence, payment lock, entitlement, subscription, settlement, refund or provider-call surface. It is suitable only for the receipt-only `INBOX_RECEIVE` purpose.

## 2. Implementation

New class: `PostgresPaymentEventCapability` in `postgres_payment_capabilities.py`.

Behavior:
- requires the caller-owned psycopg transaction to be active;
- validates bounded charge ID, positive user ID, payload, currency, positive amount, exact bool/nullable-bool types and timezone-aware timestamps;
- uses a single `INSERT ... ON CONFLICT (charge_id) DO NOTHING` to claim the receipt identity atomically;
- on conflict, reads and compares user ID, payload, currency, amount, recurring flags and expiry;
- raises a conflict error if any immutable field differs;
- returns inserted/duplicate as the existing boolean contract requires;
- reads status without exposing the raw database connection or any mutation beyond receipt creation.

No SELECT-then-INSERT race is used for claiming a new receipt.

## 3. PostgreSQL type and serialization mapping

For `telegram_payment_events`:
- `is_recurring`: BOOLEAN NOT NULL;
- `is_first_recurring`: nullable BOOLEAN;
- other fields retain the G426 mapping: BIGINT user/amount, TEXT identifiers/payload/currency/status/timestamps and nullable TEXT expiry/failure reason/processed time.

The source SQLite implementation stores these flags as integer 0/1/NULL. The PostgreSQL adapter binds Python bool/None explicitly. This choice is recorded in G426; it is not an implicit driver coercion.

Payment timestamps use the exact source SQLite serialization rule:
`value.astimezone(timezone.utc).isoformat()`.
This deliberately preserves the `+00:00` suffix and variable fractional-second behavior rather than using the ExternalOperation fixed-microsecond `Z` serializer.

## 4. Tests authored

Seven focused fake-driver test functions cover:
1. runtime conformance to `PaymentEventCapability`;
2. one-time insert, atomic conflict clause and bool bindings;
3. duplicate receipt with matching immutable fields;
4. same charge ID with changed user identity fails closed;
5. status read;
6. invalid non-positive user ID rejected before SQL;
7. inactive transaction rejected before SQL.

The test file is `tests/test_postgres_payment_capabilities.py`. Tests have been authored but not executed; no pass count is claimed.

## 5. Composition and readiness boundary

The adapter is not yet exposed by a PostgreSQL builder or session composition. The `INBOX_RECEIVE` path remains unavailable in PostgreSQL runtime until:
- the complete additive PostgreSQL schema artifact and migration are separately approved and implemented;
- the PostgreSQL builder returns this adapter only for the receipt-only purpose;
- PG17 integration tests prove insert races, duplicate matching/conflict, rollback and transaction behavior.

The adapter must not be added to generic payment UoWs or combined with settlement capabilities.

## 6. Non-actions

- No executable DDL, migration, grants or role changes.
- No Neon or live PostgreSQL connection.
- No GitHub Actions run and no local pytest/compile run.
- No payment/provider/Telegram calls.
- No runtime wiring, SQLite changes, merge, PR or deployment.
- No database or production configuration changes.

## 7. Verdict

The source-only T1 PostgreSQL payment receipt adapter now matches the narrow backend-neutral protocol and preserves the SQLite receipt semantics, including immutable duplicate comparison and timestamp serialization. It is not yet integrated or production-ready. Continue with the payment intent reservation/checkout-claim adapter after its complete contract and schema mapping are reviewed.
