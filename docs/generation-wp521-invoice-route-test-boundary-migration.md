# WP521 — migrate stale invoice-route test doubles to the current service boundary

## Status
Test-only change, committed on `integration/final-diagnostic-polling-postgres-2026-12-21`.
Baseline: WP520 commit `649957af17d58cbbf560186dafe366005df8e61d`.
Implementation commit: `169429124f964e8e150e1034d77981061ba22edf`.

## Finding
Four tests in `tests/test_payment_event_finalization.py` patched `commercial.create_payment_intent` and `commercial.mark_payment_intent_failed`. The current `commercial.py` no longer imports or calls those legacy functions. Its `_buy` route now uses:
- `reserve_payment_invoice_operation`
- `start_payment_invoice_operation`
- `finish_payment_invoice_operation`

The old monkeypatches therefore targeted attributes that are absent from the current module and did not represent the live invoice workflow.

## Change
Added a focused test helper `_stub_invoice_operation()` that stubs only the current service boundary and records the finish request.

Updated four route tests to assert the durable operation outcome selected by `_buy`:
- definitive Telegram invoice rejection -> `RETRYABLE_FAILURE` with the invoice payload;
- uncertain provider exception -> `UNKNOWN`, with no payload-based failure finalization;
- successful invoice creation followed by message-delivery failure -> operation remains `SUCCEEDED`;
- successful invoice creation and delivery -> operation remains `SUCCEEDED`.

The tests continue to isolate Telegram network calls. They now exercise the route's actual imported orchestration functions rather than stale legacy storage names.

## Verification
- Re-fetched the committed test file from the target branch.
- Confirmed all four tests use the new helper.
- Confirmed no remaining monkeypatch references to `commercial.create_payment_intent` or `commercial.mark_payment_intent_failed` in this file.
- Pytest was not run: no complete local repository checkout is available in this environment. No claim of runtime test success is made.
- Full-suite verification remains required in the repository's Python 3.11 CI environment, subject to Actions quota and explicit approval before triggering a workflow.

## Boundaries
No production source, SQL, schema, migration, database, provider settings, Telegram, production environment, merge, or deployment was changed. The actual UoW/service implementations were not modified. The legacy direct-storage helpers remain in place; this change only removes stale test doubles from the current route tests.
