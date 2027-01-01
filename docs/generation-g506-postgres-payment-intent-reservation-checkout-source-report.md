# G506 — PostgreSQL payment-intent reservation and checkout-claim source report

Date: 2027-01-02
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Scope: source-only reservation, checkout-claim and definitive invoice-failure persistence.

## 1. Result

Added `PostgresPaymentIntentReservationCapability` in `postgres_payment_intent_capabilities.py`.

This is deliberately a narrow adapter slice. It does not claim conformance to the broader `PaymentIntentCapability` protocol, which also includes premium-plan creation. It is not exposed by a transaction-manager builder and is not runtime-wired.

## 2. Implemented operations

- `reserve_payment_intent`: validates bounded inputs and recurring-consent evidence; expires stale pending/checkout intents using the existing 30-minute and 10-minute windows; refuses a second live intent; inserts the intent with the exact existing consent evidence.
- `claim_payment_intent_for_checkout`: checks exact user/payload/currency/amount, allowed plan, recurring-consent version/hash/period/action evidence, consent and invoice timestamps, same-query idempotency, stale checkout reuse, competing live intents and an active subscription; updates only after all guards pass.
- `mark_payment_intent_failed`: changes only the exact user's still-pending intent to failed and returns whether exactly one row changed.

All statements use bound psycopg `%s` parameters. The adapter requires an active caller-owned transaction and matching Authorization Fence and dedicated payment lock for the same positive user ID. It does not open, commit, rollback or close the connection.

Timestamp persistence follows the existing SQLite payment-intent serializer: UTC `datetime.isoformat()`, not the fixed-microsecond ExternalOperation serializer.

## 3. Tests authored

Added `tests/test_postgres_payment_intent_capabilities.py` with 15 focused test functions (including parameterized invalid-input and stale/future invoice cases). Coverage includes:
- lock ownership before SQL;
- stale intent expiration and reservation;
- second live intent refusal;
- invalid reservation evidence rejected before SQL;
- same-query checkout idempotency;
- changed recurring-consent evidence rejection;
- active subscription refusal;
- stale/future invoice rejection and competing live-intent refusal;
- invalid expected consent evidence rejected before SQL;
- zero-row definitive-failure update and inactive-transaction rejection;
- guarded checkout update;
- pending-only failure update and lock enforcement.

Tests have not been executed. No pass count is claimed.

## 4. Explicitly deferred: premium plan creation

The broader SQLite payment-intent capability also creates a premium plan by mutating `action_tasks`, `task_reminders` and `action_plan_revisions`.

Source review found that the SQLite settlement implementation relies on `action_tasks.task_revision` and `task_reminders.schedule_revision`. The current PostgreSQL USER_DATA mapping in G372 does not include those revision columns in its declared PostgreSQL schema. Implementing premium-plan creation against that incomplete mapping would silently drop task/reminder revision increments and violate existing source behavior.

Therefore this adapter does not implement `create_premium_plan`. A separate schema mapping decision and a complete settlement capability slice are required before that operation can be implemented. No column or DDL was invented.

## 5. Boundaries and non-actions

- No PostgreSQL builder or session composition changes.
- No changes to the SQLite adapter or runtime service selection.
- No PostgreSQL DDL, migration, grants, roles or database access.
- No Neon connection or production configuration changes.
- No GitHub Actions run and no local pytest/compile run.
- No Telegram/provider calls, merge, PR or deployment.

## 6. Verdict

The three reservation/checkout lifecycle operations now have a PostgreSQL source adapter and focused fake-driver regression tests. This is not full payment-intent parity, not a complete PaymentIntentCapability implementation and not production-ready. Continue with a schema-backed settlement/premium-plan mapping decision before implementing entitlement writes.
