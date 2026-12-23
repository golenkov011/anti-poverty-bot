# G160 — Trusted provider evidence and claim-not-started proof contract

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: documentation and static contract design only.

## 1. Purpose and boundaries

This packet specifies the two trust boundaries required by the approved P0 ExternalOperation model and the P1 design:

1. ProviderHistoryVerifier — determines whether authoritative provider history proves a specific external effect and its outcome.
2. ClaimNotStartedProofIssuer — determines whether a specific claimed operation provably never crossed the provider-invocation boundary.

P0's private Python factories are not a security boundary. A handler, admin command, test fake or arbitrary application caller must not be able to manufacture trusted evidence by constructing a DTO or calling a private helper.

This document does not authorize source edits, test edits, schema/DDL, migrations, database inspection, Telegram API calls, GitHub Actions, production changes, deployment, merge or PR workflow changes.

## 2. Trust model

### 2.1 Trusted inputs

Provider evidence may be issued only from:
- a response obtained by the dedicated provider gateway using its configured credentials;
- a provider response whose origin and integrity are established by that gateway;
- complete pagination or another documented authoritative completeness signal;
- exact matching of the requested provider effect identity;
- a verifier policy version that records which provider semantics were applied.

Not trusted by themselves:
- user or admin statements;
- command arguments;
- a Telegram API success-shaped response without exact identity checks;
- local payment rows without authoritative provider evidence;
- a single history page when more pages may exist;
- cached or manually copied history;
- a handler-created boolean such as confirmed=true;
- an exception message or timeout;
- a fake-provider fixture outside isolated tests.

### 2.2 Evidence is scoped

Every evidence object is bound to:
- operation_id;
- canonical operation identity digest and its algorithm/key versions;
- operation_type and provider;
- expected external reference digest;
- expected subject scope (user/chain/charge as applicable);
- operation fencing_version and lease token where the verification is resolving a claimed operation;
- verifier_policy_version;
- verification timestamp and bounded evidence reference;
- outcome classification.

Evidence for one charge, subscription chain, operation type, user or fence cannot be replayed for another.

### 2.3 No secret or raw provider reference in persisted evidence

Persist only:
- operation ID;
- pseudonymous evidence reference/hash;
- verifier policy version;
- bounded outcome code;
- verified timestamp;
- optional bounded provider-history cursor digest.

Do not persist BOT_TOKEN, provider credentials, raw Telegram charge IDs, full Telegram objects, full transaction pages, user messages, financial answers or unbounded exception text in audit/evidence columns.

The verifier may transiently handle raw provider references in memory because exact provider lookup requires them. It must not expose them through logs, exception text or generic evidence DTO serialization.

## 3. ProviderHistoryVerifier contract

### 3.1 Interface shape

The application-facing contract is narrow and query-specific:

- verify_refund_outcome(operation_snapshot, exact_charge_reference)
- verify_subscription_auto_renew_state(operation_snapshot, exact_chain_reference)
- verify_invoice_creation_outcome(operation_snapshot, exact_invoice_reference) only if invoice creation is later approved as an ExternalOperation.

Do not add a generic verify(anything) or issue_evidence(arbitrary_fields) API.

The verifier:
1. validates the operation snapshot and expected scope;
2. obtains provider history/state outside every database transaction;
3. follows all required pages/cursors;
4. validates provider and subject identity;
5. validates exact reference and operation semantics;
6. classifies the outcome;
7. returns a verifier-issued, immutable evidence object bound to the operation snapshot and current fence.

The persistence layer then rechecks the current operation status, token and fence in a separate transaction before applying evidence.

### 3.2 Evidence outcome vocabulary

Use a closed vocabulary:

- CONFIRMED_SUCCEEDED — authoritative evidence proves the exact requested provider effect completed.
- CONFIRMED_NOT_APPLIED — authoritative complete evidence proves the exact effect was not applied and provider semantics establish that a retry is safe.
- CONFIRMED_STILL_ACTIVE — for cancellation verification, authoritative state proves auto-renew remains enabled; this does not alone prove a prior request was never applied.
- CONFLICTING — evidence conflicts with the expected identity, amount semantics, recipient or local record.
- INCOMPLETE — pagination, cursor, provider response or required metadata is incomplete.
- UNAVAILABLE — provider cannot be queried or returns transient failure.
- UNCLASSIFIABLE — provider data does not expose enough semantics to distinguish the outcome.

Only CONFIRMED_SUCCEEDED may resolve the operation to SUCCEEDED.
CONFIRMED_NOT_APPLIED may move to a retryable state only when the operation-specific policy proves retry safety and the complete authoritative query covers the relevant effect window.
All other outcomes preserve UNKNOWN or move to NEEDS_REVIEW. They never authorize automatic retry.

### 3.3 Completeness requirements

The verifier must not treat a page as complete merely because it contains no matching transaction.

A result is complete only if:
- every provider cursor/page required by the API has been traversed;
- no next-page indicator remains;
- no page fetch failed or timed out;
- no cursor loop or duplicate-page anomaly occurred;
- the provider's documented history window covers the operation timestamp and exact reference;
- any required separate state endpoint has also been queried;
- the verifier has applied a documented maximum-page bound without silently truncating results.

If a maximum-page bound is reached while another page exists, classify INCOMPLETE, not “not found”.

Persist a digest of the page/cursor sequence and a count, not the raw page content. The digest is an audit aid, not a substitute for provider authority.

### 3.4 Exact matching rules

Before issuing evidence, verify:
- exact provider/account context;
- exact operation type and direction;
- exact raw reference in transient memory, compared to the reference associated with the operation;
- exact expected user/recipient/chain scope where provider data supports it;
- exact currency and amount only after their provider semantics are independently established;
- transaction identity and relationship semantics (original charge vs refund transaction) from authoritative provider documentation and observed contract.

A match on amount alone, timestamp alone, user alone or partial reference is never sufficient.

Do not infer that a refund is confirmed solely because a transaction with the same charge reference exists. The verifier must identify the provider's documented refund representation and relationship to the original charge. Refund amount sign, currency representation and whether a refund appears as a distinct transaction remain explicit provider-semantic gates until verified.

Do not infer recurring-chain identity from a convenient local field. The initial/original charge identifier used for subscription cancellation must be verified against Telegram's authoritative semantics before it is treated as the canonical external reference.

## 4. Operation-specific policies

### 4.1 Refund

Required evidence:
- exact original charge reference;
- provider record proving the refund effect for that charge;
- provider-defined refund identity/relationship;
- amount/currency only after semantics are verified;
- authoritative history completeness for the relevant interval;
- no conflicting refund record or duplicate operation outcome.

Classification:
- exact refund proven: CONFIRMED_SUCCEEDED;
- complete authoritative history proves no refund and provider semantics prove the request was not applied: potentially CONFIRMED_NOT_APPLIED, subject to owner-approved retry policy;
- partial, conflicting, ambiguous, missing semantics or incomplete history: INCOMPLETE / CONFLICTING / UNCLASSIFIABLE and no retry.

A previous refund operation in UNKNOWN must not be reissued just because a later history page is temporarily empty.

### 4.2 Subscription auto-renew cancellation

Required evidence:
- exact subscription-chain reference;
- provider state for the same subscription;
- evidence that auto-renew is disabled;
- enough provider context to distinguish this chain from other subscriptions belonging to the same user.

Disabled auto-renew can establish the desired final state, but it may not prove which actor or request caused it. For operation success, the policy must establish that the exact operation's intended effect is now satisfied and that no conflicting chain was modified.

If auto-renew remains enabled, do not automatically conclude the previous call never started. A complete authoritative state read may support a new attempt only after the retry policy proves no delayed application is possible.

Paid entitlement expiry remains unchanged by auto-renew cancellation.

### 4.3 Invoice creation (conditional)

Invoice-link creation remains a design decision in G159. If later represented as ExternalOperation, define the exact invoice identity and authoritative provider query before implementation. A local intent or an exception is not provider evidence.

## 5. ClaimNotStartedProofIssuer contract

### 5.1 Required durable invocation boundary

Before any provider call, worker must durably record an invocation-boundary event for the exact tuple:
(operation_id, lease_token, fencing_version).

The event sequence must distinguish:
- CLAIMED: lease acquired; provider call not yet authorized;
- INVOCATION_STARTED: durable marker committed immediately before entering the provider gateway;
- RESPONSE_RECORDED: provider response durably recorded;
- INVOCATION_OUTCOME_UNKNOWN: invocation began but no authoritative response was recorded.

The provider gateway must reject invocation unless it has a valid current RUNNING lease and the matching durable INVOCATION_STARTED marker. This creates a single auditable boundary.

If a crash occurs after the marker but before the actual network call, the conservative result is still UNKNOWN unless the gateway can prove no call was initiated. A false positive UNKNOWN is safer than an unsafe duplicate external effect.

### 5.2 Proof issuance

ClaimNotStartedProofIssuer may issue proof only when durable records establish all of the following:
- exact operation ID, lease token and fencing version match;
- operation remains the same expired CLAIMED attempt;
- no INVOCATION_STARTED marker exists for that exact attempt;
- no provider gateway dispatch record exists;
- no response or uncertain invocation record exists;
- worker attempt is terminal/abandoned under a defined durable lifecycle;
- the evidence store is complete for the relevant attempt.

Proof is invalid if any record is missing, corrupt, unavailable, delayed or contradictory.

A handler-provided “call did not start” assertion, worker memory flag, process-local exception, lease timeout alone or absence of a response is insufficient.

### 5.3 Fencing and one-time use

Proof is bound to the exact operation, lease token, fencing version and proof-policy version. It is consumed in the same transaction that releases the expired CLAIMED operation. The transaction rechecks:
- status is still CLAIMED;
- lease token and fencing version are unchanged;
- lease is expired according to the injected clock/policy;
- proof digest and issuer version match;
- no later attempt has superseded the claim.

The release transition increments or otherwise invalidates the old fence according to the P0 state machine and appends an audit event atomically. Replaying proof against a later claim fails.

### 5.4 RUNNING rule

Once INVOCATION_STARTED is durably recorded, lease expiry must resolve to UNKNOWN, never automatic release. A timeout, worker death or missing response after this point cannot establish that the provider did not apply the effect.

## 6. Failure and security matrix

| Case | Required result |
|---|---|
| Provider history request times out | UNKNOWN / UNAVAILABLE; no retry |
| One history page fails | INCOMPLETE; no retry |
| Maximum page bound reached with next page | INCOMPLETE; no retry |
| Exact charge not found in complete authoritative history | CONFIRMED_NOT_APPLIED only if operation policy proves safe retry |
| Same amount, wrong charge reference | CONFLICTING |
| Same charge, wrong user/chain scope | CONFLICTING |
| Refund sign/amount semantics undocumented | UNCLASSIFIABLE; no amount-based decision |
| Subscription disabled, wrong chain | CONFLICTING |
| Subscription still enabled after timeout | UNKNOWN unless complete state plus retry policy proves safety |
| Expired CLAIMED, no durable invocation marker, complete worker record | Proof may be issued |
| Expired CLAIMED, worker record unavailable | No proof; NEEDS_REVIEW |
| Expired CLAIMED, invocation marker exists | UNKNOWN |
| Expired RUNNING | UNKNOWN |
| Stale proof with old fencing version | Reject |
| Evidence replayed for another operation | Reject |
| Evidence object manually constructed by handler | Reject at verifier/persistence boundary |

## 7. Required test matrix (not yet authored)

- G160-T01 Evidence cannot be issued by handler-facing application interface.
- G160-T02 Wrong provider is rejected.
- G160-T03 Wrong exact charge reference is rejected.
- G160-T04 Wrong user/chain scope is rejected.
- G160-T05 Wrong operation type/direction is rejected.
- G160-T06 Incomplete pagination never yields CONFIRMED_NOT_APPLIED.
- G160-T07 Cursor loop and duplicate-page anomaly are rejected.
- G160-T08 Page bound with next cursor remains INCOMPLETE.
- G160-T09 Provider timeout remains UNKNOWN.
- G160-T10 Refund amount semantics absent prevents amount-based confirmation.
- G160-T11 Original-charge/refund relationship mismatch is rejected.
- G160-T12 Subscription state from a different chain is rejected.
- G160-T13 Exact disabled chain produces only the approved cancellation outcome.
- G160-T14 Expired CLAIMED without invocation marker may be released only with durable proof.
- G160-T15 Missing worker lifecycle record cannot issue proof.
- G160-T16 INVOCATION_STARTED marker prevents not-started proof.
- G160-T17 Expired RUNNING always becomes UNKNOWN.
- G160-T18 Proof replay against newer fence fails.
- G160-T19 Evidence replay against another operation fails.
- G160-T20 Persistence transition and audit append are atomic.
- G160-T21 SQLite and PostgreSQL evidence outcomes are equivalent.

These are proposed acceptance cases; no tests were created or run in this generation.

## 8. Required design decisions before implementation

1. Define the durable worker invocation record owner and storage boundary.
2. Define provider gateway idempotency behavior, if supported, without assuming it eliminates reconciliation.
3. Verify Telegram refund transaction semantics, amount sign/representation, currency and original-charge relationship.
4. Verify Telegram recurring subscription original-charge reference semantics.
5. Define complete-history coverage and any provider retention limits.
6. Define operator escalation for NEEDS_REVIEW and who may authorize a new attempt.
7. Resolve G34 and O-113 legal/retention decisions before persisting audit/evidence beyond an approved minimum.
8. Define the clock source and injected lease policy; do not add a guessed fixed lease duration.

## 9. Status

- P0 typed evidence/proof DTOs: implemented; local contract tests passed in the authorized isolated run.
- Trusted provider-history verifier: not implemented.
- Durable invocation-boundary store and proof issuer: not implemented.
- Provider semantics gates: not all closed.
- Integration tests: not authored or run.
- Production/payment readiness: NOT ESTABLISHED.

No source, test, schema, database, Telegram, production, deployment, merge or PR workflow changes were made.


## 10. Bot API-specific constraints added by G162

The verifier for this project currently targets Telegram Bot API, not MTProto.

- getStarTransactions uses integer offset and limit 1–100. The Bot API documentation does not provide total count, next_offset or snapshot consistency. A fixed page cap or absence from one scan cannot establish complete history.
- StarTransaction.id for a refund coincides with the original transaction identifier. An ID match alone is not proof of refund.
- Bot API StarTransaction has no documented refund boolean. Its amount field has no documented refund-specific sign convention. Do not classify refunds by amount sign.
- StarTransaction.receiver can identify a user as the recipient of an outgoing refund, but receiver alone is not sufficient evidence.
- RefundedPayment carries telegram_payment_charge_id, currency XTR and total_amount described as the total refunded price. The Bot API does not explicitly define a negative-value convention for this field.
- editUserStarSubscription documents a Telegram payment identifier for the subscription but does not state in its Bot API description that it must be the first recurring charge.
- MTProto's refund flag, next_offset and explicit first-payment charge_id rule must not be transferred to the Bot API verifier.

Consequently, history absence is not CONFIRMED_NOT_APPLIED unless a separate provider-specific completeness and retry-safety proof exists. When unavailable, return INCOMPLETE/UNCLASSIFIABLE and preserve UNKNOWN/NEEDS_REVIEW.
