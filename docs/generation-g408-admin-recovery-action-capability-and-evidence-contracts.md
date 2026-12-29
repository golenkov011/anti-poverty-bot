# G408 — Administrative recovery action capability and evidence contracts

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: df9c68a922652e403c095befbf899b2ad8787ca6
Status: DESIGN CONTRACT ONLY — NO REQUEST KIND APPROVED OR ENABLED; NOT AUTHORIZED FOR IMPLEMENTATION.

## 1. Purpose

G408 converts the G407 command inventory into action-level contracts for the isolated recovery API and worker approved in G404-A/G405-A/G406.

G407 has seven business families. AI usage reconciliation has two distinct outcomes (settled and definite failure), so this document defines **eight action variants across seven families**:
1. subscription-chain auto-renew cancellation;
2. Telegram Stars refund;
3. AI usage settlement reconciliation;
4. AI definite-failure reconciliation;
5. first recurring payment recovery;
6. recurring renewal recovery;
7. payment inbox event promotion to review;
8. payment inbox event reconciliation as processed from an already-existing entitlement.

These are proposed contracts, not approved API enum values. The empty initial recovery allow-list from G407 remains in force.

## 2. Authority and non-goals

Approved architecture decisions carried forward:
- recovery runs in an isolated service/worker with a dedicated database identity;
- the ordinary Telegram bot submits a private authenticated request and has no recovery DB credential;
- request identity is stable and idempotent: same ID + same immutable digest returns the existing request; same ID + different digest conflicts;
- after a committed execution boundary, ambiguous external effects are not automatically replayed;
- operator authorization (Telegram actor allow-list) and bot-to-service authentication are independent;
- retention duration is deferred to legal/privacy review; UNKNOWN and NEEDS_REVIEW are not routine-cleanup candidates.

G408 does not approve:
- any request-kind enum, subject-kind enum, command allow-list or operator authorization policy change;
- code, tests, OpenAPI, SQL/DDL, schema migration, database/Neon inspection, role/grant/credential creation;
- a recovery service, worker, API endpoint, queue, deployment or runtime configuration;
- payment, refund, cancellation, entitlement, Telegram or AI provider actions;
- PR, merge or release.

## 3. Shared action envelope and execution contract

Every future action must use the G406 immutable request envelope. Action-specific payload fields must be canonicalized and included in the server-recomputed digest. Do not put mutable state, worker lease, provider response, raw secret, database URL, raw Telegram update or unbounded financial narrative in the request.

Common execution sequence:
1. Authenticate the bot service independently of the Telegram operator.
2. Verify the Telegram actor reference against the configured operator allow-list and immutable request digest.
3. Validate request kind, subject kind, subject ID, expiry and action-specific schema.
4. Load authoritative business records from the recovery worker's approved capabilities; do not trust values copied from the Telegram command.
5. Check ownership, Authorization Fence, current state, expected version and exact evidence.
6. Claim/reserve the existing business operation using its existing idempotency and ExternalOperation identity, where an external effect exists.
7. Commit the request's EXECUTING marker before any external provider call.
8. Execute provider calls outside database transactions.
9. Finalize the existing business capability/ExternalOperation with positive evidence.
10. Finalize the recovery request separately with lease/fencing CAS and append-only audit evidence.

No request handler or worker may:
- execute arbitrary SQL or accept table/column selectors;
- create a second payment ledger or a duplicate ExternalOperation for the same real-world effect;
- manufacture a CLAIMED/RUNNING operation to adopt legacy unresolved work;
- infer NO_EFFECT from missing history or a timeout;
- automatically replay an external action after the execution marker;
- claim success when a commit outcome is unknown.

## 4. Action contract A — subscription-chain auto-renew cancellation

### Current commands and source path
- `/cancel_chain ORIGINAL_CHARGE_ID`: prepares a separate confirmation for one exact chain.
- `/confirm_cancel_chain ORIGINAL_CHARGE_ID`: claims the confirmation and invokes the shared cancellation service.
- `/chain_cancel_pending`: read-only queue.
- `/reconcile_chain_cancel`: deliberately rejects manual assertions and performs no reconciliation.

The G399-B map identifies `SQLiteSubscriptionCancellationCapability` with `get_cancellation_snapshot` and `disable_auto_renew`. Provider-side cancellation is performed outside the DB transaction by the service/orchestrator; local transitions are fenced and reconciled with ExternalOperation evidence.

### Proposed intent shape (not an API schema)
- subject kind: subscription chain;
- subject ID: stable opaque reference to the exact original charge/chain identity;
- requested action: disable auto-renew for this exact chain;
- reason code: bounded operator reason;
- no operator-supplied user ID, plan, amount or provider status is trusted as authoritative.

### Required preconditions and evidence
- exactly one chain resolves from the subject;
- chain's user ownership is established from authoritative storage;
- chain is eligible and auto-renew is currently enabled;
- no pending refund or conflicting subscription operation blocks cancellation;
- Authorization Fence permits the action;
- exact confirmation is pending, unexpired, unused and tied to the same operator/request;
- the existing ExternalOperation identity and workflow ID are stable for the real-world cancellation;
- any Telegram canceled update is linked causally to this operation before it is treated as success.

### Required capability boundary
A recovery-specific service contract must compose:
- cancellation snapshot read;
- Authorization Fence and operation ownership check;
- ExternalOperation reservation/claim/transition/audit;
- local auto-renew CAS update;
- provider cancellation call outside the transaction;
- causal event reconciliation.

Do not bypass the existing `SQLiteSubscriptionCancellationCapability` contract or substitute a new generic update helper. A PostgreSQL implementation is missing.

### Result semantics
- positive provider confirmation and matching durable cancellation evidence: SUCCEEDED;
- provider definitively rejects before effect: FAILED_DEFINITE only when no effect is proven;
- timeout, connection loss, canceled update without causal proof, or DB finalization uncertainty: UNKNOWN/NEEDS_REVIEW;
- never retry an uncertain cancellation automatically.

### First-wave status
BLOCKED: PostgreSQL cancellation adapter, worker call path, causal proof and action-specific tests are not complete.

## 5. Action contract B — Telegram Stars refund

### Current command and source path
- `/refund TELEGRAM_USER_ID TELEGRAM_CHARGE_ID`.
- Handler resolves local payment; if absent it scans Telegram history and calls `record_orphan_star_payment_for_refund` before proceeding.
- The typed refund design in G399-B is `SQLitePaymentRefundCapability`; the approved lifecycle reserves payment `paid → refund_pending` atomically with ExternalOperation, calls Telegram outside the transaction, then atomically finalizes payment/refund ledger and operation.

### Proposed intent shape
- subject kind: Telegram Stars payment;
- subject ID: opaque payment/charge reference resolved server-side;
- requested action: refund the exact charge;
- user ID and amount are derived from authoritative payment evidence, not trusted from command text.

### Required preconditions and evidence
- exact charge ID maps to one payment and intended user;
- currency, amount, invoice payload and plan match the immutable payment snapshot;
- Authorization Fence and payment-scope serialization are acquired before reservation;
- an orphan payment can be adopted only after a complete provider-history scan finds one exact match for user, charge, invoice payload and amount;
- no conflicting refund or unresolved ExternalOperation exists;
- refund operation identity uses the approved HMAC alias/fingerprint; raw charge IDs and invoice payloads must not enter fingerprints;
- provider success must be confirmed by positive evidence; absence from history is not proof of no refund.

### Required capability boundary
Use the existing refund service/capability contract:
- `get_payment_for_refund`;
- `list_refund_chain_candidates`;
- `mark_refund_pending`;
- `finalize_refund`;
- `reconcile_refunded_payment`;
- ExternalOperation reservation/claim/finalization and audit.

The legacy orphan helper `record_orphan_star_payment_for_refund` touches `payment_user_locks`, `payments` and payment-event evidence. Its migration/adoption contract must be separately proven; it must not be hidden inside a generic worker write.

### Result semantics
- positive provider refund evidence and atomic finalization: SUCCEEDED;
- definitive no-effect response: FAILED_DEFINITE only if the provider contract proves no refund;
- ambiguous response or missing provider evidence: UNKNOWN/NEEDS_REVIEW;
- no automatic second refund attempt after the execution boundary;
- entitlement revocation only through the confirmed refund capability's exact matched chain.

### First-wave status
BLOCKED: PostgreSQL refund adapter is absent; the handler's orphan path and exact capability integration require end-to-end review and isolated provider tests.

## 6. Action contract C — AI usage settlement reconciliation

### Current commands and source path
- `/ai_request_review REQUEST_ID` prepares a short-lived review.
- `/confirm_ai_request REQUEST_ID settled INPUT_TOKENS OUTPUT_TOKENS COST_KOPECKS` records a settled outcome.
- The handler calls `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation` and `reconcile_ai_request`.
- G399-C identifies the admin reconciliation helpers as direct-storage operations on `ai_requests`, `ai_usage` and `ai_request_reconciliation_confirmations`.
- Existing typed `reserve_ai_request`, `settle_ai_request_by_id` and `fail_ai_request_by_id` for the normal AI request lifecycle do not prove the admin reconciliation path is migrated.

### Proposed intent shape
- subject kind: AI provider request;
- subject ID: exact durable AI request ID;
- requested action: reconcile as settled;
- provider evidence reference: opaque bounded reference/hash, not a free-form assertion;
- token counts and cost: parsed values that must be checked against trusted provider evidence.

### Required evidence and preconditions
- exact AI request, user and billing period;
- provider evidence identifies the same request and settled outcome;
- input/output token counts and actual cost are nonnegative and consistent with provider record;
- reservation is still in the expected state and has not already been settled/released;
- no previous reconciliation with a different digest or outcome;
- user/account authorization and current lifecycle state are valid;
- settlement and reservation consumption are atomic and idempotent.

### Required capability boundary
A dedicated AI admin-reconciliation capability is required. It must not reuse a normal settlement method unless that method can prove the provider request identity and reservation ownership. It must atomically:
- lock/verify the exact AI request and reservation;
- claim the operator reconciliation intent;
- validate evidence reference and immutable result;
- settle usage/cost exactly once;
- append audit event and finalize the recovery request.

### Result semantics
- exact provider-confirmed settlement and atomic usage accounting: SUCCEEDED;
- a contradictory or missing provider record: REJECTED or NEEDS_REVIEW, not settled;
- commit uncertainty: UNKNOWN/NEEDS_REVIEW, no duplicate settlement.

### First-wave status
BLOCKED: admin-specific typed capability, evidence contract and PostgreSQL parity are absent.

## 7. Action contract D — AI definite-failure reconciliation

This is a distinct action variant from settlement.

### Proposed intent shape
- same AI request subject;
- requested action: reconcile as definitively failed;
- evidence reference proving the provider did not produce a billable settled result.

### Required evidence and preconditions
- exact request ID and provider request identity;
- provider evidence positively identifies a failed/non-settled outcome;
- no successful/settled provider record exists for that exact request;
- reservation remains eligible for release and has not already been settled or released;
- exact confirmation is single-use and bound to the same request digest.

A timeout, transport failure, missing provider history or operator's unverified statement is not definite failure.

### Required capability boundary
The same admin-reconciliation capability family may expose a distinct typed operation, but the result must be a discriminated outcome. It must release the exact reservation once, preserve audit evidence and reject conflict with any settled record.

### Result semantics
- positive provider failure evidence and atomic reservation release: SUCCEEDED;
- ambiguous evidence: UNKNOWN/NEEDS_REVIEW and no release;
- conflicting settled record: reject and preserve the settled result.

### First-wave status
BLOCKED for the same reasons as settlement, with additional proof required that a failure is truly non-billable.

## 8. Action contract E — first recurring payment recovery

### Current commands and source path
- `/payment_recover TELEGRAM_CHARGE_ID` prepares a candidate.
- `/confirm_payment_recover TELEGRAM_CHARGE_ID enabled|disabled` claims confirmation and attempts recovery.
- Source helpers include `get_payment_by_charge_id`, `get_telegram_payment_event`, `prepare_payment_recovery_confirmation`, `claim_payment_recovery_confirmation` and `recover_confirmed_first_payment`.
- G399-C classifies payment recovery prepare/claim/release/list and first-payment recovery as legacy direct-storage paths with multi-table writes and row locking.

### Proposed intent shape
- subject kind: Telegram first recurring payment;
- subject ID: exact charge/event identity;
- requested action: recover this exact first recurring payment;
- actual auto-renew state must be obtained from Telegram evidence and not accepted merely because the operator typed `enabled` or `disabled`.

### Required evidence and preconditions
- exact Telegram Stars event, user, invoice payload, amount and currency;
- if the local payment row is absent, a complete Telegram history scan with one exact match;
- proof this is the first recurring payment, not a renewal;
- exact subscription and chain identity;
- confirmation is pending, unexpired, unused and tied to the same operator/request;
- no refund, duplicate settlement, existing entitlement conflict or unresolved operation;
- payment, subscription, chain, review and event state are updated atomically and idempotently.

### Required capability boundary
A dedicated first-payment recovery capability must combine payment/event lookup, confirmation claim, Authorization Fence, payment-scope lock, exact provider proof, payment/intent/subscription/chain writes and append-only audit. It must not call a generic “activate subscription” helper with operator-supplied fields.

### Result semantics
- exact first-payment evidence and atomic entitlement recovery: SUCCEEDED;
- mismatch or missing proof: REJECTED/NEEDS_REVIEW with no entitlement;
- unknown commit: reconcile durable records; never repeat settlement blindly.

### First-wave status
BLOCKED: no demonstrated PostgreSQL recovery capability or complete atomic proof path.

## 9. Action contract F — recurring renewal recovery

### Current commands and source path
- `/payment_renewal_recover TELEGRAM_CHARGE_ID` prepares one exact confirmed renewal.
- `/confirm_payment_renewal_recover TELEGRAM_CHARGE_ID enabled|disabled` claims and applies it.
- Helpers include `prepare_payment_renewal_recovery_confirmation`, `claim_payment_recovery_confirmation` and `recover_confirmed_renewal_payment`.

### Proposed intent shape
- subject kind: Telegram recurring renewal;
- subject ID: exact renewal charge ID;
- requested action: reconcile this renewal without changing the original subscription-chain identity.

### Required evidence and preconditions
- exact Telegram renewal event with matching user, charge ID, plan, amount/currency and renewal metadata;
- existing original chain is identified and remains the same chain;
- renewal expiry and subscription period are consistent with provider evidence;
- auto-renew state is verified from provider state;
- no duplicate renewal, refund, conflicting event or prior recovery;
- confirmation is pending, unexpired and single-use.

### Required capability boundary
A renewal-specific capability must be separate from first-payment recovery. It must lock the original chain and exact payment, apply renewal metadata atomically, preserve chain ID, and append audit evidence. It must not route a renewal through first-payment creation semantics.

### Result semantics
- exact renewal evidence and atomic update preserving chain ID: SUCCEEDED;
- evidence mismatch: NEEDS_REVIEW without access extension;
- ambiguous commit: reconcile only, no second renewal application.

### First-wave status
BLOCKED: PostgreSQL adapter, exact provider evidence contract and renewal-specific tests are absent.

## 10. Action contract G — promote payment inbox event to review

### Current command and source path
- `/payment_event_review TELEGRAM_CHARGE_ID`.
- Handler reads exact event, checks whether already processed, then calls `review_telegram_payment_event`.
- G399-B maps `review_telegram_payment_event` to a fenced FINALIZE UoW that parks a payment event for review.
- G399-C separately notes that handler-side `get_telegram_payment_event` and related payment lookups remain direct-storage callers. The existence of a typed review service does not make all reads and surrounding handler paths PostgreSQL-ready.

### Proposed intent shape
- subject kind: Telegram payment inbox event;
- subject ID: exact charge ID/event identity;
- requested action: promote this event to manual review;
- bounded reason code and sanitized note.

### Required evidence and preconditions
- exact durable inbox event exists;
- event is not already processed or otherwise terminal;
- event identity and user match the provider receipt;
- no review conflict or refunded-payment terminal condition;
- the operation must not create/extend a subscription or grant access.

### Required capability boundary
Use a dedicated payment-event review capability based on the existing fenced review service. It must perform event ownership/status validation, review transition and audit append in one transaction. Any required event lookup must use the same approved capability boundary, not a parallel unrestricted storage helper.

### Result semantics
- exact event moved to review: SUCCEEDED (meaning review was recorded, not payment accepted);
- already processed/refunded or missing event: REJECTED/no-op with no entitlement;
- storage uncertainty: UNKNOWN/NEEDS_REVIEW.

### First-wave status
BLOCKED: typed SQLite service exists, but PostgreSQL adapter and end-to-end handler boundary are missing. This is a lower external-effect risk than refund/cancellation, but still mutates durable payment state and is not approved for first wave.

## 11. Action contract H — mark payment inbox event processed from existing entitlement proof

### Current command and source path
- `/payment_event_reconcile TELEGRAM_CHARGE_ID`.
- Handler calls `reconcile_payment_event_as_processed`.
- G399-C maps this helper to payment-event and review state and classifies it as a legacy direct-storage path.

### Proposed intent shape
- subject kind: Telegram payment inbox event;
- subject ID: exact charge ID;
- requested action: mark processed only because the exact entitlement already exists;
- evidence: reference to exact payment and subscription snapshot.

### Required evidence and preconditions
- exact event exists and is in a state eligible for reconciliation;
- exact payment row exists and is paid, with matching charge ID, user, currency, amount and invoice payload;
- exact existing subscription/entitlement exists with matching plan, expiry/period and chain;
- no refunded status or contradictory event;
- no new entitlement, plan, payment or subscription is created by this action;
- event transition is compare-and-set and idempotent.

### Required capability boundary
A dedicated “mark processed from existing entitlement” capability must read and lock the event, payment and subscription under the correct fence/lock order, verify the full snapshot, and update only the inbox/review status. It must not call payment settlement or premium-plan creation.

### Result semantics
- exact already-existing entitlement matches and inbox status is updated: SUCCEEDED;
- any mismatch: leave event unchanged and return REJECTED/NEEDS_REVIEW;
- commit uncertainty: reconcile the exact records, no new access.

### First-wave status
BLOCKED: direct helper has no demonstrated typed PostgreSQL capability and the proof must be transactionally consistent.

## 12. Cross-action evidence and data-minimization rules

- Store only evidence references/hashes and bounded evidence categories in recovery requests/audit.
- Keep provider payloads in the existing domain-specific receipt/ledger where legally permitted; do not duplicate them in the recovery request.
- Do not store raw Telegram charge IDs or invoice payloads in ExternalOperation fingerprints; use the approved versioned HMAC alias scheme.
- Operator-entered numeric values are claims, not provider proof.
- A screenshot or free-form reason note is not a machine-verifiable positive provider result by itself.
- Evidence must be bound to exact subject, owner, amount/currency/plan where relevant, event identity and expected state.
- The worker re-fetches authoritative evidence at execution time; preparation-time evidence may become stale.
- Every action has its own request kind, subject-kind constraints, capability and state transition. No generic “repair payment” or “run admin helper” request is permitted.

## 13. PostgreSQL and least-privilege implications

G399-B reports no PostgreSQL payment/refund/subscription-update/ExternalOperation adapters; the current capability builder is SQLite-specific and service factories fail closed on non-SQLite backend. G399-C reports active legacy direct-storage helpers in `commercial_storage.py`, including payment recovery, orphan refund recording, payment event reconciliation and AI reconciliation.

Consequences:
1. Do not grant the ordinary bot runtime broad access to payment, subscription, AI or ExternalOperation tables to make recovery commands work.
2. Do not claim that a typed SQLite capability proves PostgreSQL behavior.
3. Implement action-specific PostgreSQL adapters only after the PG17 target, schema namespace, role and migration gates are separately resolved.
4. Keep API intake and worker permissions narrow; worker permissions must be derived from approved capability methods and exact SQL, not from table-wide convenience grants.
5. Keep ExternalOperation and recovery-request state separate, with cross-references only.
6. Keep normal startup free of DDL/backfills before reducing runtime privileges.

## 14. Test matrix required before any action is enabled

All eight action variants require:
- authenticated operator allow-list and independent service-auth tests;
- request ID/digest duplicate and mismatch tests;
- exact subject ownership and stale-state tests;
- concurrent request/claim tests;
- lease expiry, fencing and stale worker tests;
- audit write failure and unknown commit tests;
- no automatic replay after execution boundary;
- ordinary runtime role denial;
- PostgreSQL 17 integration tests with rollback and affected-row assertions.

Additional action tests:
- cancellation: causal canceled-event proof, same chain identity, no duplicate provider cancellation;
- refund: exact orphan match, refund evidence, no entitlement revocation on unmatched chain, provider ambiguity;
- AI settled: exact provider settlement, token/cost accounting and single reservation consumption;
- AI failed: positive non-billable failure proof and single reservation release;
- first payment: first-recurring metadata and complete history proof for orphan;
- renewal: original chain ID preserved and renewal metadata exact;
- event review: review-only transition never grants access;
- event processed reconciliation: exact existing entitlement required and no entitlement creation.

No tests were authored or run by G408; this matrix is a contract for future implementation.

## 15. Owner decisions still required

Before any request kind can be enabled:
1. Approve or reject each of the eight action variants separately.
2. Approve exact request/subject enum values and immutable payload schema.
3. Decide whether review-only payment-event promotion belongs in the first release despite requiring durable mutation.
4. Approve action-specific evidence references and provider evidence acquisition/review procedure.
5. Approve source implementation scope for one action at a time.
6. Separately approve SQL/DDL, disposable PG17 inspection/execution, roles/grants, credentials and deployment as applicable.
7. Resolve retention/legal review and operational runbook.

No action kind is approved by this document.

## 16. Explicit non-actions

No code, tests, API schema, SQL/DDL, migration, database/Neon inspection, roles, grants, credentials, worker, API, queue, provider action, Telegram command, payment flag, runtime configuration, PR, merge or deployment was changed or performed.

## 17. Next safe step

Prepare G409 as a focused owner decision packet selecting which action contract, if any, may enter a source-only implementation slice first. The recommendation should prioritize a review-only or reconciliation action only if its typed PostgreSQL boundary and evidence contract can be completed without weakening existing payment/refund/cancellation invariants. Until the owner selects a scope, keep the recovery allow-list empty.
