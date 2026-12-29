# G425 — read-only payment review case dossier design

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: a50275606708348a6146c7837ee1ef8a1dd11f20
Scope: architecture/design only. No application source, tests, SQL/DDL, database, or runtime changes.

## 1. Goal

Define one bounded, read-only case view for an exact Telegram Stars charge under manual review. The view should assemble evidence already held in the local ledger so the operator does not have to infer a case from several unrelated queue commands.

This is an operator visibility feature, not a new payment decision engine. It must not grant access, reject a customer, repair records, retry Telegram operations, or turn missing evidence into proof of failure.

## 2. Current behavior verified on the active branch

- `/payment_review` is admin-only and read-only. It calls `list_confirmed_payment_reviews(limit=100)`.
- The storage query returns at most 100 `needs_review` rows, ordered by `created_at` without a stable tie-breaker.
- The handler displays at most 20 rows and truncates the final message at 3,900 characters. It shows charge ID, Telegram user ID, first-payment/renewal classification, amount/currency, Telegram expiry and free-text reason.
- The list omits the related durable inbox event fields, payment row, payment intent, current subscription, subscription chain, ExternalOperation refund/cancellation states, and a structured evidence verdict.
- `/payment_events` separately shows the durable event and its failure reason.
- `/payment_event_reconcile` is bookkeeping-only and can process an event only when exact already-existing entitlement evidence is verified.
- First recurring payment recovery already exists as `/payment_recover` plus `/confirm_payment_recover`.
- Renewal recovery already exists as `/payment_renewal_recover` plus `/confirm_payment_renewal_recover`.
- Both recovery paths are narrow, two-step, admin-only workflows. They are not generic manual approval or access override commands.

## 3. Proposed operator interface

Add a detail command for one exact charge, for example:

`/payment_case CHARGE_ID`

Keep `/payment_review` as a short queue. Do not overload the queue response with every joined record.

The detail response should be split into compact Telegram messages only when necessary, with an explicit part counter. It should never silently cut off a record at the Telegram message-size boundary. If the case is too large, show a clear "details incomplete; use the next page" message and provide a stable continuation token or page number.

Pagination for the queue should be deterministic:
- order by `created_at`, then `charge_id`;
- use a stable cursor based on both values, not offset-only pagination;
- display the returned range and whether more rows remain;
- do not claim the queue is empty if only a page was read.

## 4. Case snapshot contract

The snapshot is read-only and typed. It contains these sections, each with a three-state availability marker: `PRESENT`, `MISSING`, or `NOT_READ`. Contradictory records must be represented explicitly; do not silently select one.

### A. Case identity
- exact charge ID supplied by the administrator;
- owner Telegram user ID;
- invoice payload shown only as a masked suffix or stable non-reversible digest;
- event classification: first recurring, renewal, or unknown;
- review created-at timestamp and age.

### B. Telegram receipt / inbox
- event status;
- amount and currency;
- recurring flags;
- Telegram-provided subscription expiry;
- received-at timestamp;
- bounded failure reason;
- whether the durable event exactly matches the review row's immutable identity fields.

Do not query Telegram from this read-only case command. Provider history inspection remains a separate explicit operation.

### C. Local payment and invoice intent
- payment row presence, status, owner, plan, amount, currency, payload-match result;
- intent row presence, status, owner, plan, amount, currency, payload-match result;
- comparison result for each immutable field: MATCH, MISMATCH, or UNKNOWN.

Do not display full invoice payloads or unrelated personal financial data.

### D. Subscription and chain
- subscription presence, status, plan, expiry, original charge ID, latest payment charge ID;
- chain presence and count of matching candidates;
- chain state, original charge ID, latest charge ID, expiry, auto-renew state;
- exact consistency checks between subscription, chain, payment and Telegram event.

If there are multiple candidate chains, mark CONFLICT. Do not choose one.

### E. Refund and cancellation operations
- exact matching refund ExternalOperation status, if found;
- exact same-chain auto-renew cancellation ExternalOperation status, if found;
- workflow/chain correlation match result;
- legacy operation without workflow ID as LEGACY_UNCORRELATED;
- missing operation as NOT_FOUND, never as proof that no provider effect happened.

Do not infer refund success or cancellation success from a missing row, a timeout, or absence from history. Only already-recorded positive evidence may be displayed as confirmed.

### F. Evidence assessment
Use only a small, explicit enum:
- `VERIFIED_EXISTING_ENTITLEMENT`: the canonical existing-entitlement verifier returned VERIFIED;
- `NOT_VERIFIED`: evidence is missing or insufficient;
- `CONFLICT`: immutable identities contradict one another or multiple candidates exist;
- `NOT_APPLICABLE`: this check does not apply to the case type;
- `NOT_CHECKED`: the required adapter or evidence source is unavailable.

The assessment must be explanatory, not an authorization. In particular, VERIFIED_EXISTING_ENTITLEMENT only supports bookkeeping reconciliation; it does not authorize creating a new entitlement.

## 5. Consistency and security requirements

1. Admin authentication must be checked before any case data is returned.
2. Validate the charge ID as a bounded exact identifier at the command boundary.
3. Identify the owner using a minimal lookup, then re-read the full case under one caller-owned read transaction and the project's required same-user Authorization Fence ordering.
4. The detail read must not insert lock rows, update timestamps, claim an operation, or mutate any business record. If the existing lock/fence APIs cannot guarantee a genuinely read-only path, design a dedicated read-only snapshot capability rather than calling a mutating helper.
5. Read all related records from one consistent database snapshot. Do not combine independent connections whose results may describe different moments.
6. Treat Telegram and database text as untrusted display data: escape control characters, bound every field, and avoid sending raw exception details.
7. Do not expose HMAC keys, internal fingerprints, raw provider metadata, full invoice payloads, or unrelated user records.
8. Do not call Telegram, AI, refund, cancellation, or other provider APIs from this command.
9. PostgreSQL must fail closed until the exact read-only snapshot adapter and its authorization/transaction semantics are implemented and tested. SQLite support does not imply PostgreSQL support.
10. If any component cannot be read, show NOT_READ and the reason category; never convert it into MISSING or a clean bill of health.

## 6. Ponytail boundary

Prefer one compact snapshot capability and one formatter over a new service hierarchy. Reuse the canonical entitlement verifier for its existing purpose; do not duplicate its rules in the Telegram handler. Keep query composition in the storage/capability layer and formatting in the handler or a small presentation helper.

Do not create a second payment journal, new review statuses, generic approve/reject buttons, or an administrative override.

## 7. Required test plan before implementation

Tests must be authored and run on the exact candidate commit before enabling the command:
- admin-only access; unauthorized callers receive no case details;
- exact charge lookup; malformed, unknown and oversized IDs;
- complete matching case across event, review, payment, intent, subscription and one chain;
- missing payment, intent, event, subscription or chain remains explicitly missing/not verified;
- mismatched owner, payload, amount, currency, plan or expiry becomes CONFLICT;
- multiple matching chains become CONFLICT;
- refund/cancellation operation states are correlated only to the exact workflow/chain;
- missing ExternalOperation never becomes proof of no refund/cancellation;
- legacy uncorrelated cancellation operation is shown as requiring review;
- no Telegram/API call and no database mutation during detail read;
- consistent snapshot under concurrent state changes;
- pagination is stable, no skipped/duplicated rows;
- long reasons and unusual control characters cannot truncate or corrupt the response;
- response splitting never silently drops evidence;
- SQLite tests plus PostgreSQL adapter tests when PostgreSQL support is separately approved.

## 8. Implementation sequence

1. Inspect existing typed capabilities and transaction interfaces for a read-only, fence-ordered snapshot; do not assume the existing SQLite helpers are suitable.
2. Define the snapshot contract and query ownership.
3. Add focused tests for the snapshot contract and non-mutation.
4. Implement SQLite read-only snapshot only if it can meet the consistency and authorization requirements.
5. Add the admin detail command and safe bounded formatter.
6. Add stable queue pagination as a separate small change if needed.
7. Run focused tests and full suite on the exact commit; do not rely on authored-but-unexecuted tests.
8. PostgreSQL adapter, production activation, and deployment remain separately gated.

## 9. Explicit non-goals and safety boundary

This design does not authorize:
- changing payment, intent, subscription, chain, inbox, review, refund or cancellation rows;
- granting, extending, revoking or rejecting access;
- refunding or cancelling a Telegram subscription;
- manual "force approve" or "force reject";
- database schema changes, DDL, migrations, production DB access, Neon changes, backend switch, payment enablement, deployment or merge.

Unsupported or contradictory cases remain in manual review. The customer is not silently rejected, and access is not granted without the existing exact evidence and authorized recovery path.

## 10. Verification status

This is a design document based on static source inspection of the active integration branch. No application code or tests were changed or executed. No database, Neon, Telegram, production configuration, CI, PR, merge or deployment was touched.
