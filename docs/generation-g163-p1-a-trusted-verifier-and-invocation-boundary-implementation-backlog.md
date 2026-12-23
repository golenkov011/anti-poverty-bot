# G163 — P1-A trusted verifier and invocation-boundary implementation backlog

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: read-only source inspection and implementation planning. No implementation authorized.

## 1. Scope

This backlog turns G160/G162 into a dependency-ordered P1-A work package. It covers:
- provider-specific Telegram Bot API evidence acquisition and verification;
- a durable invocation boundary for ExternalOperation;
- trusted proof issuance for expired CLAIMED operations;
- evidence-bound reconciliation and exact local finalization;
- test and release gates.

It does not authorize edits to source or tests, DDL/migrations, database inspection, Telegram API calls, GitHub Actions, production changes, deployment, merge or PR workflow changes.

## 2. Source snapshot inspected

Exact branch: integration/final-diagnostic-polling-postgres-2026-12-21.

Read-only files inspected:
- external_operation.py — pure model and typed identity/state/evidence/proof values.
- external_operation_repository.py — backend-neutral repository protocols and audit/lease contracts.
- external_operation_coordinator.py — caller-owned UoW state transition coordinator.
- transaction_uow.py — purpose-bound capability and TransactionManager protocols.
- commercial_storage.py — existing payment persistence and local transaction patterns.
- commercial.py — Telegram Stars handlers and provider callsites.

No source file was changed during this inspection. This backlog does not claim that any provider verifier, durable dispatch ledger or concrete adapter currently exists.

## 3. P1-A dependency graph

Order is mandatory:

1. P1-A0 — freeze provider semantic policy and operation identity inputs.
2. P1-A1 — define durable invocation-attempt record and atomic state transitions.
3. P1-A2 — define narrow Telegram Bot API gateway and history DTOs.
4. P1-A3 — implement provider-history verifier and outcome classifier.
5. P1-A4 — implement proof issuer over durable invocation records.
6. P1-A5 — connect verifier/proof issuer to ExternalOperation coordinator using one caller-owned UoW.
7. P1-A6 — add isolated contract, adapter, crash, concurrency and failure-injection tests.
8. P1-A7 — produce release evidence and a separate owner approval request for the next implementation slice.

No step may be skipped because the launch target is near.

## 4. P1-A0 — provider policy freeze

Before source implementation, create a versioned policy table for each operation type.

### Refund policy

Established Bot API facts from G162:
- refundStarPayment takes user_id and telegram_payment_charge_id;
- RefundedPayment includes currency, total_amount, invoice_payload and telegram_payment_charge_id;
- StarTransaction.id for refund transactions coincides with the original transaction identifier;
- Bot API StarTransaction does not document a refund boolean or refund-specific amount sign.

Required policy:
- define RefundedPayment as the preferred explicit refund signal when durably received and exactly matched;
- define how to handle duplicate RefundedPayment updates;
- define whether a successfully returned refundStarPayment True response is enough to mark the operation succeeded when durably persisted;
- do not use StarTransaction.id or amount sign alone as refund evidence;
- history absence must not enable retry unless a provider-specific completeness and safety argument is approved.

### Auto-renew cancellation policy

Established Bot API facts:
- editUserStarSubscription takes user_id, telegram_payment_charge_id and is_canceled;
- the method description does not explicitly require the first recurring charge ID.

Required policy:
- keep candidate chain reference as an explicit policy input, not a hardcoded assumption;
- preserve first-recurring payment ID where is_first_recurring was received;
- verify exact Bot API chain-reference behavior after renewals before canonical identity is frozen;
- preserve paid entitlement until the current period expires;
- separate desired-state confirmation from proof that a particular network attempt caused it.

P1-A0 cannot be marked closed while either provider identity question remains unresolved for the operation being implemented.

## 5. P1-A1 — durable invocation-attempt model

### 5.1 Logical record

A durable attempt record must be correlated to:
- operation_id;
- lease_token;
- fencing_version;
- attempt_number;
- provider and operation_type;
- invocation state;
- created/updated timestamps;
- bounded provider request identity digest;
- bounded response/evidence digest where applicable.

Raw Telegram charge IDs and credentials must not be copied into generic audit fields. If the gateway needs raw charge ID, it resolves it transiently from the authorized payment context and never returns it in generic logs.

### 5.2 State machine

Proposed attempt states:
- CLAIMED_NOT_DISPATCHED — operation lease exists; gateway has not been authorized to call.
- INVOCATION_STARTED — durable marker committed immediately before gateway dispatch.
- RESPONSE_RECEIVED — response received and durably recorded.
- OUTCOME_UNKNOWN — invocation started, but response/outcome cannot be established.
- ABANDONED_WITH_PROOF — issuer established no invocation began and atomically consumed proof to release the claim.

The operation state and attempt state must be coordinated:
- CLAIMED_NOT_DISPATCHED maps to ExternalOperation CLAIMED.
- INVOCATION_STARTED maps to ExternalOperation RUNNING.
- OUTCOME_UNKNOWN maps to ExternalOperation UNKNOWN.
- RESPONSE_RECEIVED is followed by exact operation-specific verification/finalization.
- ABANDONED_WITH_PROOF permits release/reclaim only through the proof-bearing transition.

### 5.3 Atomic dispatch fence

The only component allowed to cross the provider boundary is a dedicated gateway. It must:
1. receive an operation ID and current lease token/fence, not a caller-built “trusted” DTO;
2. validate the exact operation and authorized payment context;
3. in one short transaction, record INVOCATION_STARTED and move operation CLAIMED -> RUNNING with CAS;
4. commit;
5. only then perform network I/O;
6. persist the bounded response outcome in a later transaction.

No network I/O inside a transaction.

If step 3 commits but the process crashes before step 5, the result is conservatively UNKNOWN. This can create an unnecessary manual review, but it prevents unsafe duplicate refunds/cancellations.

The gateway must not allow a second dispatch for the same operation attempt after INVOCATION_STARTED. A new attempt requires a separately approved retryable transition based on authoritative evidence.

## 6. P1-A2 — provider gateway interface

The gateway is a provider boundary, not a generic Telegram client wrapper.

Required operations:
- refund_star_payment(exact authorized payment context);
- cancel_star_subscription(exact authorized chain context);
- get_star_transactions_page(offset, limit);
- consume/refine refunded_payment update evidence through a durable inbox reference;
- get/verify subscription state only where an official Bot API method actually provides it.

Constraints:
- use configured Bot API client already owned by application runtime;
- do not construct a second bot/client or request another token;
- no Telegram calls from repository, UoW or coordinator;
- no raw response objects in persistence protocols;
- normalize only fields supported by official Bot API schema;
- distinguish transport failure, provider rejection, malformed response and successful response;
- keep rate-limit/backoff policy outside database transactions;
- preserve idempotency/reconciliation policy; do not assume refundStarPayment is safe to repeat after timeout.

The gateway interface must not expose arbitrary method names or arbitrary API arguments to callers.

## 7. P1-A3 — provider history verifier

### 7.1 Inputs

Verifier receives:
- immutable operation snapshot;
- exact operation-specific payment/chain context loaded under Payment capability;
- provider page source injected by the gateway;
- verification policy version;
- injected clock.

### 7.2 Refund verification

Preferred evidence order:
1. durably received RefundedPayment update, exact matched;
2. durably recorded successful refundStarPayment response tied to exact invocation attempt;
3. Bot API StarTransactions only as corroborating evidence, never ID-only proof.

Exact matching:
- exact telegram_payment_charge_id;
- exact user and invoice payload where available;
- XTR currency;
- exact total_amount according to the payment record and verified units;
- event/response belongs to the same operation attempt or provider refund effect;
- duplicate events are idempotent and do not create multiple successful effects.

If exact evidence conflicts, result CONFLICTING.
If only history rows exist but refund semantics cannot be distinguished, result UNCLASSIFIABLE.
If history scan cannot prove completeness, result INCOMPLETE.
None of these outcomes permits automatic retry.

### 7.3 History pagination

Bot API getStarTransactions uses integer offset and limit 1–100. It documents chronological order but no total count, next_offset or snapshot consistency.

Therefore:
- store offset, limit, returned count and response digest per page;
- stop only under a policy that does not falsely claim snapshot completeness;
- detect duplicate page digests and non-progress;
- if concurrent insertion can shift offset results, classify absence as INCOMPLETE;
- do not treat fewer than limit rows as proof of a stable complete history unless API semantics are independently established;
- do not rely on a guessed 100-page cap as completeness.

### 7.4 Cancellation verification

The verifier must not infer the correct chain reference from whichever payment row is newest. It uses a provider policy-approved chain reference and verifies exact user/chain scope. If Bot API provides no authoritative state query for the relevant effect, the verifier cannot manufacture a state-confirmed result from local assumptions.

## 8. P1-A4 — proof issuer

The proof issuer must be a separate application service with no public constructor for trusted proof values.

It reads durable attempt records through a narrow read-only capability and checks:
- exact operation, token, fence and attempt number;
- operation remains expired CLAIMED;
- no INVOCATION_STARTED marker exists;
- no gateway dispatch record exists;
- no response or unknown outcome exists;
- attempt lifecycle is complete and consistent;
- all required records are available and integrity-checked.

Proof issuance fails closed if any record is absent, unavailable, contradictory or outside retention.

The proof is consumed atomically with release:
- CAS on status/token/fence/expiry;
- proof digest and issuer version match;
- no newer attempt exists;
- audit event appended in same UoW;
- old fence invalidated.

An expired lease alone is never proof.

## 9. P1-A5 — transaction composition and local finalization

Use one caller-owned Payment/ExternalOperation UoW for local atomic work.

For refund completion:
- provider call occurs outside transaction;
- exact provider evidence is verified;
- transaction reacquires the payment user lock first;
- re-read payment, intent, subscription and operation;
- verify exact charge, user, payload, currency, amount, current operation status, token/fence and no conflicting later entitlement;
- write refund state, operation terminal state and audit event atomically;
- preserve any later valid entitlement;
- do not grant entitlement from a refund or orphan event.

For cancellation:
- provider call occurs outside transaction;
- verified desired state is matched to exact subscription chain;
- transaction reacquires payment lock first;
- sync auto-renew state, operation terminal state and audit event atomically;
- paid entitlement expiry remains unchanged.

Never call existing high-level commercial_storage functions inside this UoW if they open get_db/commit independently. Only separately approved connection-accepting low-level methods may participate.

## 10. P1-A6 — test and evidence plan

### Unit/contract tests
- verifier cannot be bypassed by constructing an evidence DTO;
- operation scope, provider, charge and chain mismatches rejected;
- exact RefundedPayment event matching;
- duplicate update idempotency;
- history-only ambiguity remains UNCLASSIFIABLE;
- incomplete pagination never yields CONFIRMED_NOT_APPLIED;
- invocation marker always blocks not-started proof;
- missing durable attempt record blocks proof;
- stale proof/fence replay rejected;
- exact lease expiry and injected clock behavior;
- no arbitrary gateway method/arguments.

### Adapter tests
- SQLite unique constraints and FK enforcement;
- PostgreSQL unique constraints and row-lock/CAS behavior;
- operation/attempt/audit atomic rollback;
- payment lock ordering;
- no nested connection/commit;
- equivalent persisted outcomes across backends.

### Failure injection
- crash before invocation marker commit;
- crash after marker commit but before network call;
- network timeout after dispatch;
- response received but persistence fails;
- provider success with local DB failure;
- duplicate RefundedPayment update;
- concurrent refund and cancellation attempts;
- stale worker resumes after a newer fence;
- incomplete or contradictory provider history;
- database unavailable during reconciliation.

### Acceptance evidence

Each test record must identify:
- exact test name;
- backend;
- fixture/provider response class;
- expected state transition;
- actual persisted rows and audit events;
- rollback/retry behavior;
- whether test is isolated fake, adapter integration or controlled provider test.

Passing fake tests cannot substitute for adapter tests. Adapter tests cannot substitute for controlled provider validation. None alone authorizes production rollout.

## 11. P1-A implementation units and approval gates

| Unit | Scope | Requires separate approval |
|---|---|---|
| A1 | Durable invocation-attempt model/repository protocol | Yes, source/test scope |
| A2 | SQLite/PostgreSQL attempt persistence adapters | Yes, source + schema/migration scope |
| A3 | Narrow Telegram Bot API gateway wrapper | Yes, source scope; live API test separately |
| A4 | ProviderHistoryVerifier and policy classifier | Yes, source/test scope |
| A5 | ClaimNotStartedProofIssuer | Yes, source/test scope |
| A6 | Shared Payment/ExternalOperation UoW adapter | Yes, source/schema scope |
| A7 | Refund/cancellation handler orchestration | Yes, source scope |
| A8 | Isolated unit/adapter tests | Yes, test scope |
| A9 | Controlled Telegram test-account validation | Yes, explicit API/account scope |
| A10 | Production migration, enablement and deployment | Separate explicit production approval |

The prior P0 permission and P0 test permission do not authorize any A1–A10 work.

## 12. Stop gates

Do not start source implementation until:
- G34 and O-113 decisions affecting lifecycle/audit retention are resolved;
- approved minimum retention and deletion behavior are defined;
- refund event/amount semantics are fixed in the policy;
- exact Bot API subscription-chain reference behavior is resolved for cancellation;
- durable worker attempt ownership and dispatch boundary are assigned;
- schema migration plan and backup/recovery are approved;
- P1-A implementation slice and tests are explicitly approved.

If any gate is unresolved, continue only documentation/static analysis and mark the affected operation NOT_READY.

## 13. Current state

- P0 pure contracts: implemented.
- Authorized isolated P0 tests: 64 passed, 0 failed.
- P1-A verifier: not implemented.
- Durable invocation ledger: not implemented.
- Proof issuer: not implemented.
- Concrete adapters/TransactionManager: not implemented.
- Telegram API live validation: not performed.
- Database schema/migrations: not created or run.
- Production/payment readiness: NOT ESTABLISHED.

No source, test, schema, database, Telegram, production, deployment, merge or PR workflow changes were made.
