# G138 — Payment Event Reconciliation Parity Implementation Packet

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review type:** read-only static analysis and implementation planning  
**Status:** implementation not authorized; no source or test files changed

## 1. Confirmed source topology

The payment inbox has two finalization entry points:

1. `mark_telegram_payment_event_processed(charge_id)` — the ordinary finalizer.
2. `reconcile_payment_event_as_processed(charge_id)` — the administrative stale-inbox reconciliation path called by `/payment_event_reconcile`.

The ordinary finalizer uses `_has_exact_committed_payment_entitlement(conn, charge_id, event)` after acquiring the per-user payment lock and re-reading the event. The reconciliation path independently repeats a weaker set of SQL checks.

Inspected source snapshots:
- `commercial_storage.py`: blob SHA `912fd97feed6a3fb4ebb6bf01ec1ad50440bb8b2`.
- `commercial.py`: blob SHA `09f496b1bf98b6ab05451ef1773a2513f8d98253`.
- `tests/test_payment_event_finalization.py`: blob SHA `849d9f2d21824a2534034a3c1699f9b91fed9acb`.
- Existing finding: `docs/generation-g137-payment-event-reconciliation-alternate-finalizer-gap.md`.

## 2. Narrow implementation proposal

Only if separately authorized:

- Modify `reconcile_payment_event_as_processed(charge_id)` in `commercial_storage.py`.
- Retain its current administrative role and its update of `confirmed_payment_reviews.status='resolved'` with `resolved_at`.
- Retain the same per-user lock and event re-read protocol.
- After acquiring the lock, re-read the complete event row and delegate all payment/intent/subscription/chain evidence checks to `_has_exact_committed_payment_entitlement(conn, charge_id, event)`.
- If evidence fails, return `False` without changing the review or inbox status.
- If evidence passes, resolve the matching pending review and conditionally transition the event from `received` or `needs_review` to `processed` in the same transaction. Require exactly one event row updated before commit.
- Do not modify the admin handler in `commercial.py` unless later static evidence proves a necessary callsite change.

Do not duplicate the helper's SQL checks in the reconciliation function. Do not change schema, DDL, payment amounts, invoice generation, Telegram calls, subscriptions, or production configuration.

## 3. Behavioral details to preserve or decide explicitly

- The reconciliation path currently returns `False` for an event already marked `processed`; the ordinary finalizer returns `True` for an already processed event. The narrow patch should preserve the reconciliation function's existing behavior unless a separate owner decision changes it.
- A missing `confirmed_payment_reviews` row must not prevent a valid inbox event from being finalized; the review update may legitimately affect zero rows.
- A pending review should be marked resolved only in the same transaction as the successful event transition.
- Failed evidence, failed conditional update, or transaction exception must not leave the review resolved while the event remains unprocessed.
- A refund-terminal event is outside this helper's accepted `received`/`needs_review` states; preserve the separate refund lifecycle and do not route it through paid-entitlement finalization.
- The helper expects the caller to hold the payment lock and pass a fresh event read. This precondition must remain explicit.

## 4. Focused test additions to prepare (not execute)

Add tests to `tests/test_payment_event_finalization.py` only if authorized:

1. Exact valid stale event is reconciled and its pending review is resolved.
2. Missing payment intent leaves event and review unchanged.
3. Intent user, plan, currency, amount, or status mismatch leaves event and review unchanged.
4. Subscription or chain plan/currency/amount/identity mismatch leaves event and review unchanged.
5. Earlier event after a later renewal rejects mismatched latest-payment user, payload, plan, currency, amount, or status.
6. Exact later-renewal evidence permits reconciliation of the earlier event.
7. No review row is present: valid event still reconciles.
8. Already processed event preserves current reconciliation return behavior and does not rewrite timestamps.
9. Concurrent reconciliation attempts cannot create duplicate or partial resolution.
10. Injected failure between review update and event update, and failure at commit, do not produce a partially committed resolution.

Tests remain authored-only until a separate explicit test-run approval. No compile, CI, or Actions run is included.

## 5. Authorization and operational boundary

The prior narrow approval covered the primary payment finalizer and its focused tests, not this alternate administrative finalizer. A separate explicit approval is required before changing `reconcile_payment_event_as_processed` or adding its tests.

This packet does not authorize or perform:
- source-code or test-file edits;
- test execution or compilation;
- GitHub Actions;
- Neon or any database access, schema changes, or migrations;
- Telegram API calls or live payment operations;
- production, Infrlo, deployment, merge, or PR workflow changes.

## 6. Acceptance condition

The two inbox finalization routes must enforce one shared exact evidence contract. The administrative route may retain its distinct review-resolution side effect, but it must not have a weaker payment-evidence standard. Release acceptance still requires separately authorized test execution and verified backend-specific coverage; this static packet is not runtime evidence.
