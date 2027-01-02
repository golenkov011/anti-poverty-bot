# G135 — Payment event finalization post-patch static verification

Date: 2026-12-23

## Scope

Static, read-only review of the narrowly approved payment inbox finalization patch on branch `integration/final-diagnostic-polling-postgres-2026-12-21`.

Reviewed files:
- `commercial_storage.py` — blob SHA `a46396402494e11865563673a5ba09e2e08d9f94`
- `tests/test_payment_event_finalization.py` — blob SHA `2121912dd33e10a4405869e21e9a846b206ac290`
- `commercial.py` — read-only compatibility review; no changes made.

No source edits, test execution, compile, GitHub Actions, database access, Telegram API calls, production changes, deployment, merge, or PR workflow changes were performed.

## Static verification results

1. The finalizer re-reads the Telegram payment event after acquiring the per-user payment lock.
2. The evidence helper is read-only and requires:
   - event status `received` or `needs_review`;
   - Telegram Stars currency `XTR`, recurring metadata and subscription expiry;
   - exact paid payment by charge ID, user, invoice payload, currency and amount;
   - exact paid intent by payload, user, plan, currency and amount;
   - active subscription with matching plan and latest payment charge;
   - exactly one subscription chain for the user and invoice payload;
   - matching original charge, latest charge, plan, currency, amount and expiry;
   - consistent first-recurring versus subsequent-recurring identity;
   - a later paid charge when the chain has advanced beyond the event being finalized.
3. The final status update is conditional on the event still being in a finalizable state and requires one affected row.
4. The existing `successful_payment` handler calls the finalizer only after `activate_subscription` returns success. The call signature remains compatible; `commercial.py` did not need modification.
5. The focused test file contains six SQLite tests covering successful exact finalization, idempotency, missing payment evidence, mismatched intent, mismatched chain, and conflicting Telegram event identity.

## Remaining verification limits

- None of the six tests has been executed.
- PostgreSQL parity for this new finalizer has not been runtime-tested.
- Concurrency behavior, rollback behavior, and failure injection remain unverified at runtime.
- The review does not prove that the patch is defect-free or production-ready.
- The test fixture explicitly selects SQLite; it does not establish Neon/PostgreSQL coverage.
- No live payment or Telegram integration has been exercised.

## Release gate

The payment finalization change remains **implemented but unverified**. Do not treat it as payment-readiness evidence and do not accept real payments on the strength of this static review.

Next required action is an explicitly authorized test run against an isolated test database only. GitHub Actions remain prohibited before 2027-01-01 absent separate approval. No production database URL, production bot token, or live Telegram payment flow may be used for testing.

## Permission boundary

This record is documentation only. It does not authorize:
- tests, compile, CI or Actions;
- schema or database changes;
- edits outside the specifically approved payment patch;
- production, Infrlo, Neon production, Telegram API, deployment, merge, or PR workflow changes;
- paid services or billing changes.
