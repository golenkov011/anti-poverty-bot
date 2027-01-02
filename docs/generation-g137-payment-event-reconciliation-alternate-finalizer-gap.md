# G137 — Payment Event Reconciliation Alternate Finalizer Gap

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review type:** read-only static source review  
**Scope:** payment-event finalization and its alternate administrative reconciliation path  
**Status:** finding confirmed; source change not authorized or performed

## 1. Finding

The hardened `mark_telegram_payment_event_processed(charge_id)` path now delegates to `_has_exact_committed_payment_entitlement(...)`. That helper verifies the event against the exact paid payment, paid intent, active subscription, unique active chain, chain/subscription identity, plan, currency, amount, expiry, and latest paid renewal evidence.

A separate function, `reconcile_payment_event_as_processed(charge_id)`, remains an independent implementation of similar checks. The administrative command `/payment_event_reconcile` calls this separate function. Its checks are materially weaker than the hardened finalizer:

- It does not read or verify the matching `payment_intents` row.
- It does not verify chain plan, currency, and amount against the payment and intent.
- For an earlier event after a later renewal, its latest-payment query checks only charge ID, payload, user, paid status, and timestamp ordering; it does not verify latest-payment plan, currency, or amount.
- It therefore does not share the exact evidence contract now enforced by `_has_exact_committed_payment_entitlement`.

This creates two finalization standards for the same inbox table. The regular finalizer is strict, while the administrative reconciliation route can mark an event `processed` after a weaker evidence check.

## 2. Source evidence inspected

- `commercial_storage.py`, `_has_exact_committed_payment_entitlement` and `mark_telegram_payment_event_processed` (around lines 1379–1550 in the inspected branch snapshot).
- `commercial_storage.py`, `reconcile_payment_event_as_processed` (around lines 4095–4235).
- `commercial.py`, administrative handler `/payment_event_reconcile`, which invokes `reconcile_payment_event_as_processed(charge_id)`.

The current source blob inspected for `commercial_storage.py` was `912fd97feed6a3fb4ebb6bf01ec1ad50440bb8b2`.

## 3. Risk and classification

**Severity: HIGH — inconsistent payment-event finalization evidence.**

The finding does not show that a real payment was incorrectly processed, nor that the production bot is exposed. It identifies a code-level bypass of the stricter finalizer contract through an administrative reconciliation entry point. Runtime exploitability and database-state impact have not been tested.

## 4. Minimal remediation proposal

Preferred narrow remediation: make `reconcile_payment_event_as_processed` use the same exact evidence-verification helper and lock/re-read protocol as `mark_telegram_payment_event_processed`, rather than maintaining a second independent set of SQL checks. Keep its administrative purpose and review-resolution behavior unchanged. Add focused tests covering:
- missing or mismatched paid intent;
- chain plan/currency/amount mismatch;
- latest renewal payment plan/currency/amount/status/user/payload mismatch;
- successful exact reconciliation;
- idempotent and concurrent reconciliation;
- no event status transition on failed evidence.

Do not remove the administrative command or silently redirect its behavior without review.

## 5. Authorization boundary

The prior approval covered only the exact payment finalizer patch in `commercial_storage.py`, the corresponding `successful_payment` callsite only if needed, and preparation of focused tests. It did **not** explicitly authorize changing `reconcile_payment_event_as_processed` or the `/payment_event_reconcile` handler.

Accordingly, this review made **no source change** for this finding. No test or compile was run. No Actions, database, Neon, Telegram API, production, deployment, merge, or PR workflow operation was performed.

A separate explicit approval is required before implementing the remediation. Any later test execution remains separately gated and is not included in source-change approval.
