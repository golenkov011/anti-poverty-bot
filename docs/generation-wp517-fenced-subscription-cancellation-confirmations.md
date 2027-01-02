# WP517 - fenced subscription cancellation confirmations

## Scope

Implement the approved WP516 option B for the live administrative
`/cancel_chain` and `/confirm_cancel_chain` flow. Preparation and claim
must be serialized with the same Authorization Fence and payment lock used by
the subscription-cancellation service.

## Implementation

The `SubscriptionCancellationCapability` contract and SQLite implementation
now own three confirmation transitions:

- `prepare_chain_cancel_confirmation`: validates the exact chain and creates
  or refreshes a pending row only after the open fence and payment scope have
  been locked.
- `claim_chain_cancel_confirmation`: revalidates the row owner, admin,
  pending state and ten-minute expiry under those same locks before changing
  it to processing.
- `finish_chain_cancel_confirmation`: removes only the matching admin's
  processing row under the same locks. This is terminal queue cleanup only;
  it does not change subscription state, entitlement, or ExternalOperation.
  It is allowed after a lifecycle block so cleanup cannot be stranded solely
  because the fence later closed.

The public storage functions now delegate through the purpose-bound
subscription-cancellation UoW. The owner-ID locator reads for claim and finish
are read-only; ownership and row state are revalidated inside the fenced
transaction. The former direct SQL finish implementation was removed to avoid
a duplicate definition shadowing the fenced wrapper.

## Tests added

- Preparation and claim are refused after the Authorization Fence is blocked.
- A deterministic two-connection test holds the preparation transaction while
  account close begins; the close waits, then blocks the fence, and a later
  claim cannot proceed.
- Terminal queue cleanup remains possible after the fence is blocked and does
  not modify the active subscription or its expiry.

Existing owner, expiry, one-shot claim, acknowledged-unresolved, and queue
visibility tests remain in place.

## Security and backend boundaries

- External Telegram cancellation remains in the existing service and its
  separately fenced ExternalOperation flow; this package does not change the
  provider call or retry semantics.
- Preparation and claim use `Fence -> payment scope -> confirmation row`.
- Finish uses the same lock order but is restricted to deleting one matching
  processing confirmation.
- The capability is implemented for the current SQLite adapter. PostgreSQL
  subscription-cancellation capability parity remains unavailable and the
  application continues to fail closed there.
- No migration or schema change is required.

## Verification boundary

Baseline: `80e9de41f2421d2311438948204de3361fd416d2`
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`

Source and regression tests are saved in GitHub. Repository tests and the full
suite have not been executed in this environment, so this is not yet a
runtime-verified result. No GitHub Actions workflow was triggered. No
production database, Neon, Infrlo, Telegram API, payment provider, merge or
deployment was touched.
