# WP515 - Fence-first orphan Telegram Stars refund marker

## Scope

Move creation of an orphan Telegram Stars payment marker into the existing
purpose-bound refund unit of work. The marker is refund-only: it records a
verified external payment that is missing from the local ledger, does not grant
an entitlement, and remains visible until the ordinary refund flow resolves it.

## Required order

The public storage wrapper now performs the following operations in one
caller-owned transaction:

1. Lock the user's Authorization Fence.
2. Lock the same user's payment scope.
3. Ask the refund capability to validate and create or verify the marker.
4. Commit once through the unit-of-work manager.

The refund capability rejects marker creation when the locked fence is blocked.
An existing charge ID remains idempotent only when user, payload, XTR currency,
and amount match. A conflicting identity raises an error. The capability does
not commit, open a connection, grant a subscription, or call Telegram.

## Tests added or adjusted

- The existing orphan-marker test seeds an authorized fence and checks
  idempotent replay, identity conflict, refund-only state, and checkout blocking.
- A blocked account-close fence prevents a new orphan marker.
- A two-connection concurrency test holds the marker transaction while account
  close begins. The marker commits first; account close then blocks the fence.
  The marker remains in the financial ledger and no entitlement is created.

## Backend boundary

The current application composition exposes a concrete SQLite payment-refund
capability. The PostgreSQL session shell has no application payment-refund
capability builder. The wrapper therefore uses the existing SQLite-only
transaction-manager factory and fails closed on PostgreSQL rather than falling
back to the old unfenced direct SQL path. PostgreSQL refund capability parity
remains a separate prerequisite before this path can be enabled on that backend.

## Verification boundary

This change was prepared against branch head
17c621d8a4982de92f2032eeae6f9f1bad13cb85. Source and test changes are
committed independently from runtime operations. No production database,
Telegram API, payment provider, GitHub Actions workflow, merge, or deployment
is touched. The repository test suite has not been executed in this environment;
the added tests must be run before considering the change runtime-verified.
