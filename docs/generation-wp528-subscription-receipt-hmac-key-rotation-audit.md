# WP528 — Subscription receipt conflict, ordering, and HMAC key-rotation audit

## Scope

Read-only review of Telegram subscription update receipt identity, duplicate delivery, conflicting deliveries, sequence ordering, pending receipts, chain binding, and payment-recovery evidence. Added two isolated SQLite tests for the uncovered HMAC key-rotation replay boundary.

## Existing coverage confirmed

The current branch already tests:

- Exact duplicate delivery for the same `bot_identity/update_id` is idempotent.
- Reuse of that identity with different state, user, or invoice payload records a conflict and quarantines an unprocessed receipt.
- A conflict arriving after processing is recorded without rewriting the already-applied receipt.
- Wrong-user and invoice-payload mismatch fail closed.
- Stale update IDs are retained for review; a new sequence epoch is permitted only after the configured seven-day gap.
- A new sequence epoch is blocked while an earlier receipt remains pending.
- Recovery evidence rejects conflicting update identities, wrong bot/user, ambiguous multiple exact receipts, chain identity mismatch, stale/out-of-order receipts, and unresolved receipts on the same chain.
- Processed receipt history must have valid sequence epochs and follow T2 ordering.

## WP528 test additions

Added to `tests/test_subscription_update_service.py`:

1. `test_duplicate_delivery_uses_pinned_hmac_key_after_rotation`
   - Original receipt is stored under V1.
   - V2 becomes active while V1 remains retained.
   - Exact replay remains a duplicate and preserves the original digest and V1 key-version pin.

2. `test_duplicate_delivery_fails_closed_when_pinned_hmac_key_is_not_retained`
   - Original receipt is stored under V1.
   - Active key rotates to V2 and V1 is removed.
   - Replay raises the explicit unavailable-pinned-key error.
   - Existing receipt digest, key version, and status remain unchanged.

These tests exercise the current `record_subscription_update` service boundary and isolated temporary SQLite database. They do not read production secrets.

## Findings and boundaries

- T1 correctly selects the key version already attached to an existing receipt instead of recomputing its identity under the active key.
- Missing retained key material fails closed; the service does not silently reinterpret the old receipt under V2.
- Existing conflict handling intentionally leaves a processed receipt unchanged after a later conflicting delivery; the conflict record remains separate evidence. Recovery resolution sees the conflict identity and treats it as ambiguous.
- No source-code behavior change was required by this audit.
- This package does not prove PostgreSQL parity; the subscription-update adapter remains SQLite-specific.
- Tests were not executed because a complete local repository checkout is unavailable. GitHub Actions was not triggered.

## Change boundary

Test and documentation only. No application source, SQL, schema, migration, database, Neon, Infrlo, Telegram API, payment provider, production configuration, merge, or deployment was changed.
