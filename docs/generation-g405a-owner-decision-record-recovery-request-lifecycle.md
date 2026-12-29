# G405-A — Owner decision record: recovery request transport and lifecycle

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: f3d72ccece1e0a57e0a4bfb1c6ff56808ae17a71
Scope: record the owner's explicit approval of all five G405 decisions. Documentation only.

## 1. Accepted decisions

All five G405 owner decisions are ACCEPTED:

- **D405-01 — P3:** the Telegram bot submits requests to a private authenticated API hosted by the separate recovery service; that service persists requests in its PostgreSQL-backed durable inbox.
- **D405-02 — Stable request identity:** the bot creates one opaque request_id before submission and reuses it on every retry. The server binds it to a canonical immutable request digest. Same ID + same digest returns the existing request; same ID + different digest is a conflict.
- **D405-03 — At-most-once after execution boundary:** once a request crosses the committed execution boundary, ambiguous outcomes are never automatically replayed. They remain UNKNOWN or NEEDS_REVIEW until positive evidence and audited reconciliation support a transition.
- **D405-04 — Retention deferred:** retention duration is not selected until legal/privacy review. UNKNOWN and NEEDS_REVIEW records are excluded from ordinary cleanup and must be preserved pending explicit review.
- **D405-05 — Two-layer authentication:** the bot authenticates the Telegram actor against the configured operator allow-list, then authenticates to the private recovery API using a dedicated service credential or equivalent mutually authenticated channel. Exact cryptographic protocol, key rotation and secret storage remain open design items.

## 2. Resulting architecture

The approved target flow is:

1. Telegram update arrives at the ordinary bot.
2. Bot derives actor identity from authenticated update context and checks the operator allow-list.
3. Bot validates the closed action schema and creates a stable request ID and canonical digest.
4. Bot submits the envelope to the private recovery API over authenticated transport.
5. Recovery API validates authentication, schema, digest, request kind, target shape and expiry.
6. Recovery service commits the request and its audit record to its PostgreSQL request store before acknowledging durable acceptance.
7. A separately permissioned worker claims requests with a lease token and fencing version.
8. Worker revalidates request and authoritative business evidence, then uses the existing payment/ExternalOperation capabilities for any external effect.
9. Ambiguous provider or commit outcomes remain unresolved; no blind retry.
10. Request completion is recorded with compare-and-set and linked to immutable audit/evidence references.

The API and worker may be components of one separately deployed recovery service, but request intake and privileged execution must remain distinct code/permission paths. The ordinary bot must not receive the recovery database credential.

## 3. Invariants and non-negotiable constraints

- The request inbox is not a payment ledger and does not replace payment events, payment records or ExternalOperation.
- No arbitrary SQL, table/column selectors or free-form executable command is accepted.
- Duplicate submission is idempotent only for exact same request ID and digest.
- A lost API response after commit is resolved by retrying the same ID/digest or querying status; never by generating a new ID.
- A request is not reported as durably queued until commit is confirmed.
- Provider calls occur outside database transactions.
- UNKNOWN/NEEDS_REVIEW is never automatically replayed.
- Stale worker leases cannot finalize after a newer fencing version.
- Existing refund, cancellation, ownership, authorization-fence and evidence rules remain authoritative.
- Request/audit retention remains unresolved; no routine deletion of unresolved records.

## 4. Explicitly not approved

This decision does not authorize:
- application code, tests or executable API/worker implementation;
- SQL/DDL, schema migrations, indexes, functions, grants or role creation;
- Neon project/branch/database/schema selection or inspection;
- credentials, API secrets, signing keys or secret distribution;
- hosting/service deployment, network exposure or DNS changes;
- runtime configuration, Telegram polling changes or production activation;
- payment/refund/cancellation execution, PR, merge or release.

Those require separate scoped approvals after design and target gates.

## 5. Next step

G406 may formalize the API contract, request-state transition table, privilege boundaries and failure semantics as design-only artifacts. No implementation is implied.
