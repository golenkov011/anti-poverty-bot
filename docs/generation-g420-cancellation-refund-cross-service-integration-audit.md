# G420 — Cancellation/refund cross-service integration audit

## Status

Static source and test audit only. No application source or tests changed. No tests executed. No database, Neon, Telegram, production, CI, merge, or deployment activity.

## Scope

Reviewed the active branch `integration/final-diagnostic-polling-postgres-2026-12-21` at parent commit `ac0cfa1db278a28ea4e86d8f485b7770694191b1`.

Files reviewed:
- `subscription_cancellation_service.py` — `7667397ab58d1a1eb54763420abffd8d46456504`
- `payment_refund_service.py` — `57d9381d61ea758ce7e55076e93cb2d431b32843`
- `postgres_transaction_session.py` — `b1a713353d8bea847523b85c6d75e9037fa5b3a5`
- `transaction_manager.py` — `718450e018c65499245fdd8e4fc0ca99416ded4f`
- `sqlite_payment_capabilities.py` — `58c1e5224fa68beb62ab39153210a60fdd4d60db`
- `tests/test_subscription_cancellation_service.py` — `9f77905ff0b302af11dedc7ce8536d9093cae3dc`
- `tests/test_payment_refund_service.py` — `6094e9c7900d135ec4f8fa4f689715799e88d15f`
- `tests/test_commercial_handlers.py` — `ca671633e2fea7dc1b998309ca8d4031a03a663e`

## Findings

### 1. Cross-operation guards exist in both directions

- Refund service refuses to dispatch while a same-chain cancellation is unresolved, including UNKNOWN and legacy cancellation records without a stable workflow identity.
- Cancellation service refuses to dispatch while a same-chain refund is unresolved, and also blocks a legacy `refund_pending` payment without an ExternalOperation.
- The cancellation and refund operations use the same stable subscription-chain workflow identity.
- SQLite write sessions start with `BEGIN IMMEDIATE`; this serializes competing writers before their reservation/check transaction. The external Telegram call is made outside the database transaction after the operation is durably reserved.

### 2. Existing tests prove the guards separately, not the complete service sequence

Existing tests:
- `test_cancellation_is_blocked_while_same_chain_refund_is_unknown`
- `test_refund_is_blocked_while_same_chain_cancellation_is_unknown`
- `test_refund_is_allowed_after_same_chain_cancellation_succeeded`
- `test_refund_stops_if_subscription_cancellation_finalization_fails`
- `test_cancel_subscription_does_not_repeat_telegram_call_when_local_finalize_fails`

Important limitation:
- The two service-level mutual-exclusion tests seed an ExternalOperation row directly; they do not call the opposite service to create it.
- `test_refund_is_allowed_after_same_chain_cancellation_succeeded` also seeds a successful cancellation operation directly.
- The handler-level failure test substitutes a fake cancellation service and a stub refund service.
- Subscription-update handler replay tests mock T1/T2/reconciliation functions.

Therefore the repository has meaningful unit/service and handler coverage, but no located test that executes the real cancellation service and then the real refund service against the same SQLite database in one scenario.

### 3. Proposed narrow integration test

Add one test-only scenario after the test runner is available:

1. Build one isolated SQLite database containing the ExternalOperation schema, payment, active subscription, subscription chain, payment inbox/review tables, and Authorization Fence.
2. Configure both services to use the same database path, HMAC key version/key, and deterministic clock.
3. Start with the subscription and chain marked auto-renew enabled.
4. Call the real `execute_subscription_cancellation` with a Telegram stub returning confirmed success.
5. Assert cancellation operation is SUCCEEDED and the local subscription/chain auto-renew state is disabled.
6. Call the real `execute_payment_refund` for the same charge with a Telegram refund stub returning confirmed success.
7. Assert exactly one cancellation call and one refund call; payment is refunded; subscription is cancelled; the chain is review_required; both ExternalOperations are SUCCEEDED.
8. Replay the refund request and assert it does not dispatch a second refund.

This is a test proposal, not an implementation or an approval to broaden service behavior. Prefer extending an existing service test module with a dedicated shared fixture only if the resulting fixture stays small and explicit; do not introduce a generalized test framework.

### 4. PostgreSQL remains a separate production blocker

The transaction abstraction has PostgreSQL session methods for refund/payment capability construction, but the two external-operation services still use SQLite-only connection factories:
- `payment_refund_service._connection_factory()` raises unless backend is SQLite.
- `subscription_cancellation_service._connection_factory()` raises unless backend is SQLite.

No production PostgreSQL capability adapter for the required refund and subscription-cancellation operations was found in the active branch tree. A generic PostgreSQL session shell is not equivalent to those adapters being implemented or wired into the services.

Do not enable PostgreSQL or switch the runtime backend until the exact adapters, fence-first row locking, same-connection transaction boundaries, affected-row checks, rollback/idempotency behavior, and PostgreSQL integration tests are implemented and verified.

## Decisions and boundaries

- No behavior change is proposed by this audit.
- No DDL, migration, schema execution, DB inspection, Neon access, Telegram calls, production configuration, payment activation, PR, merge, or deployment is authorized by this document.
- The G416 legacy-inbox cleanup gate remains unchanged and must not be bypassed.
- The proposed cross-service test must be written test-first and run on the exact candidate commit before its result is described as verified.
- Until a runnable test environment is available, retain the current code and describe these conclusions as static audit findings only.

## Verification status

- Static source review: completed for the files listed above.
- Test execution: not performed.
- PostgreSQL runtime verification: not performed.
- Live Telegram/provider verification: not performed.
