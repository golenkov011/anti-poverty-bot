# G489 — Payment event admin queue payload projection correction

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Base HEAD: `3cb0699cfb573630bc48bfd5cc9dc668e48ecf33`

## Finding

The `/payment_events` handler did not print the Telegram invoice payload, and its handler test asserted that the payload was absent from the Telegram response. However, the backing `list_pending_telegram_payment_events()` SQL projection still selected the raw `payload` column.

This contradicted the existing storage regression test, which asserts that the returned queue row has no `payload` key, and the G488 data-minimization intent.

## Change

Removed `payload` from the SELECT projection used by the administrative pending-payment-event queue.

The exact payment-event lookup used by payment reconciliation remains unchanged and continues to return the payload where required for exact identity/evidence checks. No schema, stored data, payment processing, settlement, recovery, entitlement, or provider behavior changed.

## Test coverage and verification limits

- Existing `test_telegram_payment_event_inbox_is_idempotent_and_tracks_review` asserts that queue rows do not contain `payload`.
- Existing `test_payment_events_command_is_admin_only_and_read_only` asserts that the payload is not rendered in the admin response.
- The focused and full pytest suites were not run because no local repository checkout/runtime was available.
- GitHub Actions was not started; quota status was not rechecked in this change.
- No database, Neon, Infrlo, Telegram, payment provider, merge, or deployment operation was performed.

This is a source-level correction. It is not evidence that production runtime or the test suite has passed.
