# G199 — AI Request Cost, Quota and Answer-Delivery Lifecycle Audit

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-24  
**Source baseline:** commercial.py blob 7b5fdc0f84917926f5acb73321ba3a35fba60907; commercial_storage.py blob 9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17  
**Related:** G184, G185, G186, G191, G192, G198  
**Scope:** static review of the current /ask request path and durable AI reservation/settlement functions. No source, test, schema or runtime changes.

## 1. Executive conclusion

The current /ask flow follows a conservative provider-cost policy in two important failure cases: an uncertain provider exception leaves the reservation open for manual reconciliation, and a local settlement failure after provider success does not release the reservation. This avoids silently treating a potentially billable call as free.

However, the flow settles accounting before attempting Telegram answer delivery. If Telegram delivery fails after settlement, the request is already terminal and the answer exists only in handler memory. There is no durable answer-delivery outbox or retry record in the inspected path. The user may receive no answer while the AI request quota and measured provider cost remain consumed.

Separately, the current code does not durably distinguish provider accepted/unknown, provider completed, accounting settled, and answer delivered as separate lifecycle facts. The request ledger has a compact reserved/settled/failed state model, while operationally meaningful delivery state is not persisted.

## 2. Current /ask sequence

Static source inspection shows this order:
1. Check privacy consent.
2. Validate question, active subscription, AI consent, configured global limits, provider configuration and tariff.
3. Load the user's financial profile and calculate the AI context.
4. Redact and cap the question, estimate a maximum cost, and call begin_ai_request() to reserve quota and money.
5. Call the external AI provider.
6. If provider call raises, leave the reservation pending for manual reconciliation and tell the user not to retry immediately.
7. If provider returns, call settle_ai_request_by_id() to replace reserved cost with measured local cost and record tokens.
8. If settlement fails, keep the reservation for reconciliation and do not send the answer.
9. If settlement succeeds, call message.answer(answer).

The Telegram send in step 9 is outside the settlement try/except and there is no durable delivery receipt or recovery queue in the inspected path.

## 3. Findings

### G199-F01 — Answer delivery is not durable after successful settlement

**Severity:** HIGH for user experience and paid-value integrity.

After settle_ai_request_by_id() commits, the handler calls message.answer(answer). If Telegram rejects the send, times out, or the process stops between settlement and delivery, the request remains settled and the answer is lost from durable application state. A repeat /ask creates a new provider request and can consume another quota unit and provider cost.

This is not evidence that such a failure has occurred in production; it is a statically visible recovery gap.

**Required design:** persist a minimal answer-delivery record/outbox correlated to request_id before acknowledging completion; store the generated answer only if retention, encryption, access and deletion rules are approved. Alternatively, design an explicit non-persistent policy and clearly disclose that failed delivery can consume quota, but this provides weaker paid value.

### G199-F02 — Provider uncertainty is conservatively reserved but not provider-correlated

**Severity:** HIGH.

When answer_financial_question() raises, the handler preserves the reservation and does not retry automatically. This is safe against an undercount where the provider may have accepted the request. The local request record, however, is not shown as carrying a provider request identifier or authoritative provider billing evidence. Manual reconciliation therefore remains operator-attested rather than machine-verified.

**Required design:** retain UNKNOWN/review state for ambiguous provider outcomes; correlate provider request IDs and authoritative usage evidence where the provider exposes them. Do not automatically release or repeat uncertain calls.

### G199-F03 — Quota semantics count reservations, not necessarily successful answers

**Severity:** MEDIUM; owner/product decision required.

begin_ai_request() increments ai_usage.request_count when the reservation is created. The count is not decremented when a confirmed failed provider call is finalized, and it remains consumed for uncertain calls and for successful calls whose answer delivery later fails. Thus the current limit is an attempt/reservation quota, not a guaranteed count of answers delivered to the user.

This may be a deliberate anti-abuse and cost-control policy, but it should be stated clearly in tariff terms and product UX. No owner decision to change this accounting is inferred.

### G199-F04 — Measured local cost is not the same as authoritative provider billing

**Severity:** HIGH; previously identified by G185.

The settlement function accepts token counts and actual_cost_kopecks from the caller and replaces the reservation with that value. The local accounting path does not itself verify provider billing records. If provider usage metadata is absent, partial, or interpreted incorrectly, the final cost can be inaccurate. The exact source and confidence of the values must be retained for audit.

### G199-F05 — Consent/revocation races remain an independent blocker

**Severity:** HIGH; previously identified by G192.

The /ask handler checks privacy and AI consent before creating the reservation and calling the provider. The inspected flow does not establish a shared durable per-user fence that serializes consent revocation against reservation, provider dispatch and answer delivery. This audit does not close G192; a later unified consent/dispatch lifecycle must address it.

## 4. Recommended lifecycle model

Do not overload the current ai_requests status with every provider and delivery state. Keep accounting state and delivery state distinct, correlated by request_id.

Candidate milestones:
- RESERVED: quota and maximum-cost reservation committed.
- DISPATCH_STARTED: durable marker committed before provider invocation.
- PROVIDER_UNKNOWN: call outcome is ambiguous; no automatic retry/release.
- PROVIDER_SUCCEEDED: provider response and usage evidence captured.
- ACCOUNTING_SETTLED: reservation replaced with measured cost under guarded transaction.
- ANSWER_PENDING: answer delivery has a durable pending record, subject to approved retention controls.
- ANSWER_DELIVERED: Telegram acknowledged the send; record only the minimal delivery receipt.
- NEEDS_REVIEW: provider evidence or local settlement cannot be safely reconciled.

Any terminal failure or cancellation must preserve whether provider cost may have occurred. A Telegram send failure after accounting settlement must not trigger a second AI call automatically.

## 5. Acceptance cases to add before implementation

- G199-A01: provider definitive rejection before acceptance; apply only the approved release/quota policy.
- G199-A02: provider timeout after possible acceptance; retain UNKNOWN and block blind retry.
- G199-A03: provider success followed by settlement DB failure; reservation remains recoverable and no answer is sent prematurely.
- G199-A04: settlement succeeds, Telegram send definitively fails; answer remains recoverable without a second provider call.
- G199-A05: Telegram send timeout with unknown delivery; avoid duplicate answer sends unless a safe idempotency strategy exists.
- G199-A06: process crash between provider response, settlement, outbox persistence and Telegram delivery.
- G199-A07: duplicate delivery worker execution; at-most-once or explicitly tolerated duplicate semantics.
- G199-A08: user revokes AI/privacy consent while provider call is in flight; no post-revocation disclosure, and cost evidence remains reconcilable.
- G199-A09: provider usage missing or partial; do not silently treat an unverified zero as authoritative final cost.
- G199-A10: answer record retention expiry and account deletion; apply approved legal and lifecycle rules.

## 6. Decisions and blockers

Owner decisions are required before implementation for:
- whether tariff quota means attempts, provider-accepted requests, successful completions, or delivered answers;
- whether answer text may be persisted, and if so its encryption, retention, access and deletion rules;
- what counts as definitive Telegram delivery evidence versus an unknown send outcome;
- whether and how provider request IDs and billing records can be obtained from the selected provider;
- how delivery retries interact with privacy revoke and account deletion.

Legal/retention blockers from G34 and O-113 remain open. No retention period is invented here. The G185 pricing/reservation concerns and G192 consent/dispatch race remain separate linked blockers.

## 7. Explicit non-actions

No source or test files changed. No tests or compile ran. No provider API, Telegram API, database, Neon, production, GitHub Actions, deployment, merge or PR workflow was touched.

**Conclusion:** the current flow protects against releasing a potentially billable uncertain request, but it does not guarantee delivery of a paid AI answer after successful settlement. Durable answer delivery and explicit quota semantics are the next design decisions; implementation requires separate approval.