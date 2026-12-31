# WP520 — inventory of legacy direct payment mutators

## Status
Documentation-only audit. Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`.
Baseline HEAD: `3bc8da673c496f0fb9da7e530a546a01d497248e`.
Date: 2026-12-31.

## Scope and method
Reviewed the current branch tree (130 Python files) and inspected the active runtime payment entry points and service modules:
- `commercial.py`
- `commercial_storage.py`
- `payment_confirmation_service.py`
- `payment_intent_service.py`
- `payment_refund_service.py`
- `payment_recovery_provider_evidence.py`
- `admin_payment_event_review_service.py`
- `subscription_update_service.py`
- `subscription_cancellation_service.py`

Also inspected payment-related tests including `tests/test_commercial_storage.py`, `tests/test_payment_event_finalization.py`, `tests/test_postgres_integration.py`, `tests/test_commercial_handlers.py`, `tests/test_successful_payment_handler.py`, `tests/test_payment_intent_service.py`, `tests/test_payment_confirmation_service.py`, `tests/test_payment_refund_service.py`, `tests/test_subscription_update_service.py`, `tests/test_subscription_cancellation_service.py`, and `tests/test_admin_payment_event_review_service.py`.

The inventory below distinguishes legacy module-level direct-storage functions from similarly named methods on purpose-bound UoW capabilities. A name match alone is not evidence that the old helper is called.

## Findings by helper

| Legacy helper in `commercial_storage.py` | Runtime finding | Test/dependency finding | Disposition |
|---|---|---|---|
| `create_payment_intent` | No import/call found in `commercial.py` or the inspected active services. | Used extensively by legacy storage tests and PostgreSQL integration tests. | Retain until test migration and broader reference scan; do not delete now. |
| `mark_payment_intent_failed` | No direct helper call found in live route/service modules. `payment_intent_service.py` calls `uow.payment_intents.mark_payment_intent_failed`, a capability method inside a payment UoW, not the module-level helper. | Imported/called by legacy storage tests; stale monkeypatch references also appear in payment-event tests. | Retain pending test migration; capability method is the current path. |
| `claim_payment_intent_for_checkout` | No direct helper call found in `commercial.py`. `payment_intent_service.py` calls `uow.payment_intents.claim_payment_intent_for_checkout` inside a payment UoW. | Used by legacy storage and opt-in PostgreSQL integration tests. | Retain pending test migration; do not confuse capability method with helper. |
| `record_confirmed_payment_for_review` | No direct call found in inspected active route/service modules. | Used by legacy storage, event-finalization and opt-in PostgreSQL integration tests. | Retain pending test migration. |
| `mark_telegram_payment_event_review` | No direct call found in inspected active route/service modules. | Used by legacy storage, event-finalization and opt-in PostgreSQL integration tests. | Retain pending test migration. |
| `mark_telegram_payment_event_processed` | No direct call found in inspected active route/service modules. | Used extensively by event-finalization and opt-in PostgreSQL integration tests. | Retain pending test migration. |
| `mark_telegram_subscription_chain_cancelled` | No direct call found in inspected active route/service modules. | Legacy storage and opt-in PostgreSQL integration tests use it. | Retain pending test migration. |
| `mark_subscription_cancelled` | No direct call found in inspected active route/service modules. | Legacy storage and opt-in PostgreSQL integration tests use it. | Retain pending test migration. |
| `sync_subscription_auto_renew` | No direct call found in inspected active route/service modules. | Legacy storage and opt-in PostgreSQL integration tests use it. | Retain pending test migration. |
| `mark_payment_refund_pending` | No direct call found in inspected active route/service modules. | Legacy storage, event-finalization and opt-in PostgreSQL integration tests use it. | Retain pending test migration. |
| `mark_payment_refunded` | No direct call found in inspected active route/service modules. | Legacy storage, event-finalization and opt-in PostgreSQL integration tests use it. | Retain pending test migration. |
| `reconcile_payment_event_as_processed` | No direct call found in inspected active route/service modules. | Legacy storage, event-finalization and opt-in PostgreSQL integration tests use it. | Retain pending test migration. |

## Important qualifications

1. The current `commercial.py` module contains no references to these twelve legacy helper names. The active service modules inspected use purpose-bound UoW capability methods for the relevant payment-intent/cancellation/refund workflows.
2. In particular, `payment_intent_service.py` uses `uow.payment_intents.mark_payment_intent_failed(...)` and `uow.payment_intents.claim_payment_intent_for_checkout(...)`. These are not calls to `commercial_storage.mark_payment_intent_failed()` or `commercial_storage.claim_payment_intent_for_checkout()`.
3. `tests/test_payment_event_finalization.py` still exercises multiple legacy direct-storage helpers through `commercial_storage as cs`. It also contains monkeypatch references to `commercial.create_payment_intent` and `commercial.mark_payment_intent_failed`; since the current `commercial.py` inspection found no such attributes imported, those tests require separate validation and may be stale.
4. `tests/test_postgres_integration.py` imports and exercises legacy helpers directly. These are test-only call sites, and the module is opt-in; its existence does not establish that production PostgreSQL runtime uses these helpers.
5. The inspected tests show a substantial legacy compatibility surface. Removing the helpers now would break tests and could erase useful legacy-storage coverage before equivalent UoW coverage exists.
6. This is not a mathematically complete repository-wide call-site proof: GitHub's code-search endpoint returned incomplete/empty results, and the remote repository could not be cloned in this environment. The current-branch tree was enumerated, but the constrained remote file inspection focused on the runtime modules and payment-related test modules listed above. Uninspected secondary modules, scripts, dynamic imports, or indirect references remain an explicit coverage limitation.

## Decision
Do not delete or rename any of the twelve legacy helpers in WP520.

Next safe step:
- complete a local/authoritative full-tree textual reference scan when repository content is available as a complete checkout or equivalent indexed snapshot;
- migrate legacy tests one logical group at a time to the current purpose-bound UoW APIs, while preserving tests that intentionally verify compatibility behavior until their replacement coverage exists;
- after each migration, run focused tests and the full suite in the supported Python 3.11 environment;
- only then classify each helper as removable, compatibility-only, or still required.

No runtime source, tests, SQL, schema, migrations, provider settings, database, Telegram, GitHub Actions, production, merge, or deployment were changed or executed by this audit.
