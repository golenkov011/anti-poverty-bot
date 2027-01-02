# WP516 - subscription cancellation confirmation fence audit

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Reviewed HEAD: `f44ba94e1470c4153d86a8b4bb5cd3bd3e65d23c`
Scope: read-only audit of the live administrative `/cancel_chain` and
`/confirm_cancel_chain` preparation/claim/finalization path after WP515.

## 1. Findings

The external Telegram cancellation itself is fenced. The current handler delegates
the provider operation to `subscription_cancellation_service.execute_subscription_cancellation()`.
Its reservation and claim phases use the dedicated subscription-cancellation UoW,
acquire Authorization Fence before the payment scope, and reject a blocked fence
for an ordinary ADMIN actor. Provider I/O happens only after the fenced claim
transaction commits.

Three local confirmation mutations still use direct `get_db()` transactions
without Authorization Fence:

- `commercial_storage.prepare_chain_cancel_confirmation()`: reads the chain and
  upserts a pending second-step confirmation.
- `commercial_storage.claim_chain_cancel_confirmation()`: changes pending to
  processing before the fenced cancellation service is invoked.
- `commercial_storage.finish_chain_cancel_confirmation()`: deletes a processing
  confirmation after a terminal service result.

The live `/cancel_chain` handler calls prepare. The live
`/confirm_cancel_chain` handler calls claim before calling the fenced service,
and calls finish after a terminal result or when the chain disappeared.

## 2. Effect and risk boundary

The missing Fence on these three confirmation writes is not evidence that
Telegram cancellation can bypass the fence: the provider operation is separately
fenced at reserve and claim. A blocked fence should prevent the external call.

However, a blocked user can still receive a new pending confirmation, and a
previously pending confirmation can still be changed to processing before the
service rejects the provider operation. This can leave stale operator workflow
state and a misleading processing queue item. The final delete is bookkeeping
only and does not change subscription entitlement or provider state.

The old direct-storage helpers `mark_telegram_subscription_chain_cancelled()`,
`mark_subscription_cancelled()` and `sync_subscription_auto_renew()` also
perform subscription writes without the new cancellation UoW. They were not
found in the current `commercial.py` handler imports or the inspected
cancellation/update service call paths. Their removal or migration should be
handled only after a repository-wide callsite and test dependency check; this
audit does not label them unreachable.

## 3. Existing tests and gaps

Existing commercial-storage tests cover two-step ownership, expiry, one-shot
claiming, acknowledged-unresolved state, and queue visibility. Handler tests
cover successful two-step admin cancellation and service failure behavior.
Cancellation-service tests cover blocked fences and actor restrictions.

The inspected tests do not establish that the preparation and claim writes
themselves are serialized with Authorization Fence. In particular, there is no
test that:
- blocks the fence, then attempts `/cancel_chain` preparation and asserts no
  pending confirmation is created;
- prepares while the fence is open, blocks the fence, then attempts claim and
  asserts no processing transition occurs;
- races preparation/claim against privacy revoke or account close using
  independent connections and deterministic synchronization.

## 4. Decision boundary

G456 already identified this as a product/owner choice:

- **A - preserve current preparation behavior:** allow local confirmation
  preparation/claim after a lifecycle block, relying on the fenced service to
  reject Telegram dispatch. This knowingly permits stale local queue state.
- **B - fence preparation and claim:** require an open Authorization Fence for
  ordinary admin preparation and claim. If the fence is blocked, do not create
  or consume a confirmation. This is the safer default for predictable operator
  workflow and avoids creating new administrative work after account lifecycle
  closure.

Recommendation: **B**. Keep the final cleanup path separately idempotent and
non-entitlement-changing; do not make a confirmed provider effect impossible to
record merely because the fence later became blocked. Account-close actor
cancellation remains a separate service flow and must retain its narrow
ACCOUNT_CLOSE exception.

Implementing B requires a purpose-bound capability/UoW method or an extension of
the existing subscription-cancellation capability, not a raw getter followed by
direct SQL. The owner decision must also state whether a processing confirmation
may be cleaned up after a blocked-fence service rejection.

## 5. Boundaries

- Read-only source and test audit; no source, test, SQL, schema or migration
  changes in this package.
- No tests or compile run.
- No GitHub Actions run.
- No database, Neon, Infrlo, Telegram or payment-provider access.
- No production setting change, merge or deployment.
- PostgreSQL subscription-cancellation adapter parity remains a separate gate.
