# WP531 — read-only subscription-update recovery scan

## Scope

Implemented the first executable slice of WP530: a purpose-bound, read-only scan of durable Telegram subscription-update receipts still in `received` state. No background worker or startup scheduling is included yet.

## Contract

- New transaction purpose: `SUBSCRIPTION_UPDATE_SCAN`, strictly read-only.
- New `SubscriptionUpdateRecoveryScanCapability` exposes exactly one operation: `list_oldest_received_per_user`.
- Candidate DTO contains only `user_id`, `bot_identity`, `update_id`, `state`, and `received_at`.
- HMAC digest, digest key version, invoice payload, payment profile, and mutation methods are not exposed.
- Page size is an integer from 1 through 100; boolean values are rejected as integers.
- Cursor is a positive integer `user_id` or `None`.
- Each page returns at most one oldest `received` receipt per user, ordered by user ID and then by that user's `received_at`, `update_id`, `bot_identity`.
- The existing `(user_id, status, received_at, update_id)` index is reused. No schema change is required.
- The scan UoW ends before callers invoke T2; it acquires no Authorization Fence or payment lock.

## Backend behavior

- SQLite implements the scan through the existing purpose-bound capability builder and a read-only transaction.
- PostgreSQL implements the protocol method as an explicit fail-closed error. No PostgreSQL scan support or parity is claimed.
- The service validates page size and cursor before opening a database connection.

## Tests added

- One oldest pending receipt per user; `needs_review` rows excluded.
- Sensitive digest/payload fields absent from candidate DTO.
- User-ID keyset pagination across pages.
- Invalid page sizes and cursors rejected.
- Transaction purpose rejects write mode and capability surface remains read-only.
- PostgreSQL adapter explicitly fails closed.

## Verification and limitations

The tests have been added but **not executed**. The repository is not cloned into the local runtime, network DNS previously prevented a clone, and GitHub Actions has not been run. No claim is made that the new tests pass or that the branch builds.

This package does not start a worker, change Telegram handlers, modify production configuration, touch SQLite/Neon databases, run migrations, call Telegram/provider APIs, merge, or deploy.
