# G165 — RefundedPayment inbox and trusted evidence ingress gap

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: read-only source inspection and contract planning only.

## 1. Purpose

G165 follows G164's finding that a durable Telegram RefundedPayment event is the strongest candidate Bot API signal for refund reconciliation. This packet verifies whether the current application actually receives and persists that event, and defines the smallest safe future ingress contract.

No source, tests, schema, database, Telegram API, production, deployment, merge or PR workflow changes are authorized or performed.

## 2. Source inspected

Exact branch: integration/final-diagnostic-polling-postgres-2026-12-21.

Read-only files:
- commercial.py — payment router and refund/cancellation handlers.
- commercial_storage.py — commercial schema and payment persistence.
- main.py — router registration and allowed update resolution.
- bot.py — general bot router.
- G164 source snapshot hashes are recorded in G164.

Findings from the inspected files:
- commercial.py registers successful_payment and BotSubscriptionUpdated handling, but no explicit RefundedPayment service-message handler was found.
- commercial_storage.py creates telegram_payment_events for successful_payment inbox events, but no dedicated refund-event inbox/table or persistence function was found.
- commercial.py admin_refund currently relies on refundStarPayment response and getStarTransactions history reconciliation; it does not consume a durable RefundedPayment inbox record.
- main.py includes the general and commercial routers and uses Dispatcher.resolve_used_update_types(); there is no separate refund-event ingestion worker or durable queue in the inspected startup path.
- bot.py has no explicit RefundedPayment handler in the inspected source.

Scope limitation: this is a targeted inspection of the payment router, storage module and startup/router registration, not a claim that no string or unrelated test fixture exists anywhere in the repository.

## 3. Critical correction to G160/G164 integration assumptions

G160/G164 identify a durably received, exact RefundedPayment event as a preferred provider evidence source. G165 establishes that the current inspected application does not yet have the corresponding explicit handler or durable inbox.

Therefore:
- RefundedPayment is not currently available as a persisted evidence source to the refund workflow.
- It must not be described as already integrated or used by the current verifier.
- Before a trusted verifier can rely on this event, the application needs a narrowly scoped inbound handler, durable event persistence, exact matching and an idempotent reconciliation path.
- This is a new source + schema + migration + test work package requiring separate explicit approval.
- The existing refund history helper must not be treated as an equivalent substitute.

## 4. Proposed ingress contract

### 4.1 Handler boundary

Register a dedicated Message handler for the Bot API refunded_payment service-message field.

The handler must:
1. accept only a message with a RefundedPayment object;
2. extract the Telegram sender/user identity and exact RefundedPayment fields;
3. validate that the object is structurally complete;
4. normalize only documented fields;
5. pass a typed event to a narrow storage/application service;
6. never call refundStarPayment or alter subscription entitlement;
7. acknowledge processing only after durable persistence succeeds, using Telegram update delivery semantics as available.

Do not infer the original user from a command argument or from a charge-only lookup when the event itself contains the sender identity.

### 4.2 Minimal persisted fields

Candidate fields:
- telegram_payment_charge_id (exact provider charge reference; stored in the dedicated payment-evidence context, not generic audit);
- user_id (sender identity);
- invoice_payload;
- currency (expected XTR);
- total_amount (integer in smallest currency units);
- provider_payment_charge_id (optional, if supplied);
- received_at;
- processing_status (received, matched, needs_review);
- bounded failure_code;
- evidence_schema_version.

Do not store the complete Telegram message JSON, bot token, credentials, raw exception strings or unrelated user content.

Raw charge IDs are sensitive operational identifiers. Their storage, access and retention must be restricted to the payment evidence boundary and governed by the pending legal/retention decisions. Generic ExternalOperation identity/audit should use the approved pseudonymous digest, not raw charge IDs.

### 4.3 Identity and idempotency

Candidate idempotency key: telegram_payment_charge_id, subject to the Bot API guarantee that this event identifies the refund for the original charge.

On first event:
- insert one inbox row;
- do not mark payment refunded solely because the event arrived;
- leave status received until exact local payment matching succeeds.

On duplicate event with identical immutable fields:
- treat as idempotent;
- do not create another refund or another entitlement transition.

On duplicate event with conflicting user, payload, currency, amount or provider charge reference:
- do not overwrite the original event;
- move to needs_review or record a conflict entry under a separately approved audit policy;
- do not issue trusted evidence.

### 4.4 Exact matching to local payment

Before issuing a verifier token, require:
- exact telegram_payment_charge_id == local payment charge_id;
- exact user_id;
- exact invoice_payload;
- currency == XTR and matches local payment currency;
- total_amount matches the expected payment amount using the established Telegram Stars integer unit;
- provider_payment_charge_id matches if both sides have it;
- local payment state is compatible with refund reconciliation (paid or refund_pending), or already refunded idempotently.

Do not grant access or extend a subscription from a RefundedPayment event.
Do not shorten unrelated or later subscription entitlement.
A refund event for an orphan or unknown payment goes to manual review; it does not create an entitlement.

### 4.5 Evidence issuance

Only a dedicated ProviderHistoryVerifier may convert the durable inbox row into trusted provider evidence. The handler itself must not construct a trusted evidence DTO.

The verifier must bind evidence to:
- operation_id and canonical operation identity;
- exact charge reference digest and algorithm/key versions;
- exact user, payload, currency and amount;
- inbox event immutable-field digest;
- operation type STARS_PAYMENT_REFUND;
- current operation fence/lease;
- verifier policy version.

The persistence finalizer then rechecks the operation fence and payment identity in the shared transaction before marking the refund operation SUCCEEDED and the payment refunded.

If event fields conflict or local DB state is unavailable, preserve the event and operation for review; do not discard the provider signal or retry the refund.

## 5. Relation to existing payment inbox

Current telegram_payment_events is the inbound successful_payment inbox:
- charge_id, user_id, payload, currency, amount, recurring flags, expiry and processing status;
- it is used to finalize subscription activation after exact entitlement persistence.

Do not overload this table with a second event lifecycle whose meaning differs:
- successful_payment is evidence of an incoming payment and may activate a subscription after local validation;
- refunded_payment is evidence of an outgoing refund and may finalize a refund operation after exact validation.

Keep separate event tables or use a rigorously typed common inbox only if a future schema design proves event-type isolation and independent retention/access semantics. G165 recommends a separate typed refund inbox for the first implementation to avoid mixing inbound entitlement activation with outbound refund finalization.

## 6. Failure handling

| Scenario | Required behavior |
|---|---|
| Event malformed or missing charge ID | Do not issue evidence; log bounded failure code |
| Payment row not found | Persist event for review; no entitlement |
| User mismatch | Conflict; no finalization |
| Payload mismatch | Conflict; no finalization |
| Currency not XTR | Conflict; no finalization |
| Amount mismatch | Conflict; no finalization |
| Duplicate identical event | Idempotent no-op |
| Duplicate conflicting event | Needs review; preserve original |
| DB unavailable before persistence | Handler must not claim durable receipt; allow provider update retry where Telegram delivery semantics permit |
| DB unavailable after persistence but before acknowledgement | Duplicate delivery is idempotent |
| Operation already succeeded | Verify exact same charge and return idempotently |
| Operation fence changed | Reject stale evidence application |
| Later subscription exists | Preserve it; refund only exact historical payment |
| Event arrives before local payment activation finalization | Store event; reconciliation waits until payment/intent evidence is consistent |

## 7. Required acceptance tests (not authored or run)

- G165-T01 Handler accepts only RefundedPayment service messages.
- G165-T02 Missing charge reference is rejected.
- G165-T03 Event is durably persisted before considered received.
- G165-T04 Duplicate identical event is idempotent.
- G165-T05 Duplicate conflicting immutable fields go to review without overwrite.
- G165-T06 Exact user mismatch does not issue evidence.
- G165-T07 Exact payload mismatch does not issue evidence.
- G165-T08 Currency mismatch does not issue evidence.
- G165-T09 Amount mismatch does not issue evidence.
- G165-T10 Optional provider charge ID mismatch is rejected when both sides provide it.
- G165-T11 No payment row creates review-only event, not entitlement.
- G165-T12 Handler never calls refundStarPayment.
- G165-T13 Handler never changes subscription or entitlement.
- G165-T14 Verifier evidence is bound to operation ID, charge digest, fence and policy version.
- G165-T15 Stale operation fence cannot finalize.
- G165-T16 Payment refunded state, operation SUCCEEDED and audit event commit atomically.
- G165-T17 DB failure rolls back finalization but preserves the durable inbox event.
- G165-T18 Duplicate event after finalization is idempotent.
- G165-T19 A later valid subscription entitlement remains unchanged.
- G165-T20 SQLite and PostgreSQL inbox constraints and finalization outcomes are equivalent.

No tests were authored or run.

## 8. Required approval boundaries

The following are separate approval scopes:
1. Add the inbound RefundedPayment handler and typed event DTO.
2. Add the dedicated refund inbox schema/migration and connection-accepting repository.
3. Add verifier issuance and operation finalization integration.
4. Add unit and adapter tests.
5. Perform controlled Telegram test-account validation.
6. Apply any migration or enablement to production.

The existing P0 implementation approval and test permission do not authorize any of these changes.

## 9. Current status

- Existing successful_payment inbox: implemented.
- Explicit RefundedPayment handler: not found in inspected payment router.
- Dedicated durable refund-event inbox: not found in inspected commercial schema.
- Trusted RefundedPayment evidence issuance: not implemented.
- Current _telegram_refund_confirmed history matcher: remains insufficient as trusted evidence under G160/G162.
- Production/payment readiness: NOT ESTABLISHED.

No source, test, schema, database, Telegram, production, deployment, merge or PR workflow changes were made.
