# G493 — AI flow source audit and contract reconciliation

Date: 2026-12-31  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Parent: `c8e7705b6419ee839564ee2409ffcc453e4779a1`  
Status: documentation-only source audit and reconciliation proposal; no source/schema/test authorization.  
Related: G42, G201, G203–G207, G214, G463, G464, G467, G492.

## 1. Scope and non-actions

This document consolidates a fresh source-level review of the current AI provider adapter, `/ask`, legacy AI settlement/reconciliation, USER_DATA capabilities and lifecycle deletion against the existing AI target contracts.

It records current behavior and contract conflicts. It does not approve a new physical schema, retention period, provider evidence source, quota semantics, implementation, test execution, migration or production action.

No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes are included.

## 2. Current source behavior confirmed

### 2.1 `/ask`

The current handler performs these steps:

1. Reads financial context and authorization under USER_DATA UoW.
2. Estimates a reservation and calls `uow.ai_consent.reserve_ai_request()`.
3. Opens a second USER_DATA UoW and calls `authorize_ai_dispatch()`.
4. Commits that read-only authorization check.
5. Calls `answer_financial_question()` outside the transaction.
6. Settles through legacy `settle_ai_request_by_id()`, which opens its own storage connection.
7. Opens another USER_DATA UoW and calls `authorize_ai_answer_delivery()`.
8. Sends the answer directly through Telegram.

The dispatch authorization does not persist an invocation marker or canonical ExternalOperation. A revoke/close can therefore commit after the check but before the provider call. The check is not the provider-dispatch linearization point.

The answer-delivery check is also separate from Telegram send. A revoke/close can commit after the check and before `message.answer()`. No durable delivery intent or Telegram outcome record is created.

### 2.2 Provider adapter

The current `ai_assistant.py`:

- uses `AsyncOpenAI` with `timeout=20.0` and `max_retries=0`;
- supports Yandex and an OpenAI-compatible configurable base URL;
- selects prices by substring matching a configured model identifier;
- estimates a reservation from input character count and output-token cap;
- reads prompt/completion token counts from response usage;
- computes actual cost locally from the configured model price;
- substitutes the reservation as the cost when usage is absent or both token counts are zero;
- returns answer, token counts and a cost integer, but no typed provider receipt/evidence object.

Consequences:

- `max_retries=0` reduces SDK retry ambiguity but does not prove that an exception means the provider did not accept the request.
- A configured OpenAI-compatible base URL is not bound to a distinct approved provider tariff identity.
- Substring model matching is not a sufficient exact pricing identity.
- Missing usage and zero usage are not distinguishable in the returned tuple.
- A reservation fallback is a conservative exposure estimate, not provider-confirmed settled cost.
- Provider request/event identity, exact pricing version, billing currency and evidence provenance are not durably bound to settlement.

No claim is made here about the provider's actual billing API or invoice availability; those must be established from the selected provider's documented evidence contract.

### 2.3 Legacy settlement and reconciliation

- `settle_ai_request_by_id()` and `fail_ai_request_by_id()` delegate to `_finish_ai_request()`, which opens its own connection and changes `ai_usage` plus `ai_requests`.
- `prepare_ai_request_reconciliation()`, `claim_ai_request_reconciliation()` and `reconcile_ai_request()` also open their own storage transactions.
- These legacy functions do not acquire the Authorization Fence.
- The admin handler authenticates the administrator, and its displayed text correctly distinguishes manual operator attestation from independent provider confirmation.
- The current reconciliation record does not contain a typed provider receipt or independently verifiable evidence reference.
- A manually entered `failed` outcome is allowed only as an operator assertion that the provider console confirms no charge; this remains an attestation, not automatic provider proof.

Admin authentication does not replace the missing user lifecycle fence in the transaction.

### 2.4 Lifecycle deletion

The SQLite lifecycle allowlists delete `ai_requests` and `ai_usage` on privacy revoke and account close. The helper also deletes reconciliation confirmation rows before deleting the user-owned AI rows.

The lifecycle path does acquire the user's fence first, but it does not first enumerate and hand off post-invocation AI operations because the current AI flow has no durable invocation marker or AI ExternalOperation.

This is not repaired by merely removing AI tables from the deletion allowlist. Such a change would silently introduce an unapproved retention policy. The required minimum evidence, legal purpose, linkage and retention duration remain owner/legal gates.

## 3. Contract reconciliation findings

### 3.1 G463 versus G467: T1 quota mutation order is inconsistent

G463 §3 canonical local order places request and ExternalOperation/aliases before user quota projection, and accounting events/bucket after quota. However, its T1 phase list places user quota update after accounting event and bucket projection.

G467 §3 T1 places user quota reservation before request identity and ExternalOperation creation.

G463 §3 T3 places user quota before accounting events, while its T3 phase contract places accounting event and bucket projection before user quota.

The documents therefore do not define one exact mutation order for all T1/T3 resources. The high-level approved hierarchy remains Fence first, then one global domain serialization resource, then domain rows; it does not by itself resolve the local order.

**No order is selected by this audit.** Before implementation, the owner-approved contract must distinguish:
- lock acquisition order;
- mutation/insert order;
- unique-key and foreign-key dependencies;
- rollback atomicity requirements.

A single sequence must then be used by reserve, start, settle, reconcile and lifecycle handoff. TDD cannot substitute for this contract decision.

### 3.2 Global budget serialization key is incomplete in G463

G42 defines the project budget bucket key as `(period, provider_code, model_route, currency_basis)`. G463 describes a global serialization resource as provider/model/period and does not explicitly include `currency_basis`.

The lock identity must map exactly to the chosen bucket identity. Whether currency is fixed globally to RUB or part of the key remains an owner decision; do not silently omit it from a multi-currency design.

### 3.3 Existing USER_DATA AI surface is legacy-only

The current `UserDataAIConsentCapability` combines consent mutation, reservation, dispatch authorization and delivery authorization. It does not expose project budget events/projection, AI ExternalOperation, typed provider evidence, evidence-only completion or durable delivery.

G464 correctly proposes separate purposes:
- `AI_DISPATCH`;
- `AI_EVIDENCE`;
- `AI_DELIVERY`.

Do not add all future AI behavior to USER_DATA as a convenience. Keep consent management and approved user-data lifecycle there, with narrow evidence-only access for already-started work.

### 3.4 AI ExternalOperation is not yet a runtime capability

Current ExternalOperation domain and adapters do not define AI identity/fingerprint semantics. Payment-specific identity and generic OPERATIONAL/product context must not be reused as shortcuts.

The future AI operation needs:
- one stable opaque logical operation identity before provider I/O;
- a typed AI domain and allowlisted fingerprint schema;
- explicit provider/model route and pricing identity;
- a durable invocation-start marker committed before provider I/O;
- exact fencing/versioned state transitions;
- provider correlation only where supported and approved;
- no prompt, answer, financial profile, raw provider payload or secret material in generic operation journal.

Whether the provider supports idempotency is not established by this source audit. Do not claim exactly-once provider execution without a documented provider contract.

## 4. Consolidated target transaction boundaries

The following preserves the existing G463/G464/G467 target intent without inventing the unresolved local order.

### T0 — context read

- USER_DATA read UoW.
- Lock fence first; capture authorization version.
- Verify current privacy consent, AI consent, lifecycle and entitlement.
- Read only the required financial context.
- Keep question/profile snapshot in memory only.
- Commit before the next phase.

### T1 — reservation

- AI_DISPATCH UoW.
- Lock fence first and require the T0 authorization version to remain current.
- Acquire exactly one canonical global budget serialization resource after the fence.
- Verify consent, lifecycle, entitlement and the final O203-06 quota policy.
- Resolve a stable request identity and one canonical AI ExternalOperation.
- Atomically persist user quota reservation, project reservation event and bucket projection with the request/operation.
- Commit once.

The exact local row/mutation order remains blocked by §3.1. No legacy helper that opens its own connection may run inside this UoW.

### T2 — invocation marker

- AI_DISPATCH UoW, separate short transaction.
- Lock fence first; revalidate exact authorization version and current consent/lifecycle.
- Resolve exact request and exact ExternalOperation in the approved local order.
- Verify PREPARED/CLAIMED state, lease/fencing version and absence of a prior invocation marker.
- Persist RUNNING and minimal provider/model/pricing/invocation metadata plus audit.
- Commit before provider network I/O.

If revoke/close wins before T2, provider call is prohibited. If T2 commits first, the operation is potentially billable and its minimum evidence must survive lifecycle changes under the approved retention policy.

### N — provider call

- Outside all DB transactions and locks.
- No automatic retry after ambiguous timeout/process uncertainty.
- Return a typed result distinguishing provider-confirmed usage, authoritative no-charge/not-started, and ambiguous/unknown.
- Keep answer payload out of global accounting and ExternalOperation journal.

### T3 — evidence completion

- AI_EVIDENCE UoW.
- Lock retained user fence first, even if blocked; blocked fence permits only exact evidence completion for a previously started operation.
- Acquire the same global budget serialization resource.
- Resolve exact request, optional reconciliation confirmation and exact ExternalOperation in one approved local order.
- Verify durable T2 marker and typed evidence.
- Append one idempotent project accounting event and update the bucket projection atomically.
- Apply user quota only under O203-06 and approved retention semantics.
- Transition exact ExternalOperation and append audit atomically.
- Commit once.

Timeout, missing provider history, process restart, lease expiry or missing user row never proves zero cost. UNKNOWN exposure remains conservative. Operator attestation remains distinguishable from provider-verified evidence.

### T4 — answer delivery

- AI_DELIVERY UoW.
- Lock fence first; verify current privacy/AI consent, lifecycle and exact settled request.
- Claim one delivery attempt with lease/fencing metadata.
- Commit, then send through Telegram outside the transaction.
- Record confirmed or UNKNOWN delivery in a separate transaction.

If answer payload persistence is not approved, do not invent a durable payload store. Accept the weaker guarantee: ambiguous Telegram delivery becomes UNKNOWN and is not automatically resent. Delivery failure must never trigger another provider call.

### T5 — revoke/close evidence handoff

- Fence transition blocks new reservation, invocation marker and answer delivery.
- Enumerate exact unresolved AI operations in stable order.
- Preserve and hand off minimum evidence for every operation whose T2 marker committed.
- Pre-marker reservation may be released only with durable proof that provider invocation did not start.
- Post-marker operations remain potentially billable until trusted evidence or separately approved operator attestation resolves them.
- Only then perform the user-data deletion categories approved by D-05/O-113.
- Do not silently retain all AI rows or delete all AI rows.

## 5. Required provider evidence and pricing contract

Before implementation, define a typed adapter result with mutually exclusive outcome classes:

1. **Provider usage confirmed** — trusted provider evidence identifies the provider/model route, exact pricing version or invoice basis, usage quantities, currency and stable event/correlation identity where available.
2. **Provider no-charge confirmed** — authoritative evidence proves no charge or proves request was not accepted.
3. **Ambiguous/unknown** — timeout, missing usage, conflicting records, incomplete history or unverified operator statement.

The evidence verifier must bind the result to the exact canonical operation. Raw prompts, answers, provider payloads, API keys and raw provider IDs must not be copied into generic journal fields.

Pricing must use an exact allowlisted tuple, not substring matching. At minimum the reviewed identity must distinguish provider, base URL/route, exact model, currency and pricing version. Tax, credits, free tiers, discounts and FX treatment require provider-backed evidence and owner policy. No actual provider invoice semantics are assumed here.

A local token-price calculation may remain a provisional estimate when authoritative usage is unavailable, but it must be labelled as estimate/exposure, not confirmed spend.

## 6. Required lifecycle and delivery policy gates

Still open; this document does not resolve them:

- O203-06: what counts against the user's plan quota.
- D-05/O-113: legal purpose, minimum retained linkage, access and retention duration for in-flight AI evidence.
- D-08/G42: provider settlement and delivery behavior after revoke/close.
- Provider evidence: which source is authoritative for usage/no-charge, and how evidence is correlated.
- Answer payload: whether any answer content may be persisted, and for how long.
- Telegram delivery: exact definition of confirmed, not-sent and UNKNOWN; no automatic resend on ambiguity absent an approved duplicate-safe contract.
- Currency: RUB-only or multi-currency, currency basis and FX evidence.
- AI ExternalOperation domain, identity/fingerprint allowlist and additive schema version.
- Project bucket/event schema, migration and historical backfill provenance.
- PostgreSQL AI adapters and independent-connection concurrency proof.

## 7. Required test plan before source acceptance

TDD sequence: author a focused failing test for each behavior, implement the smallest change, run focused tests, then full repository suite when the environment and approved execution window permit. No test is considered passed unless actually executed.

Required behavior coverage:

- T0 authorization version changes before T1: no reservation/provider call.
- Two identical T1 retries: one logical request, one operation, one reservation.
- Concurrent users at the global budget boundary: no budget overrun.
- Revoke wins before T2: marker rejected and provider call count zero.
- T2 wins before revoke: evidence survives; T3 may settle under blocked fence.
- Provider success plus T3 commit failure: no answer delivery; exposure remains recoverable.
- Provider timeout after possible acceptance: UNKNOWN; no automatic release or retry.
- Missing/zero provider usage: not represented as confirmed zero cost.
- Exact pricing route/version mismatch: automatic settlement rejected or review-required.
- Duplicate provider evidence/event key: one accounting effect.
- Authoritative no-charge evidence: one release only.
- Operator attestation and provider receipt remain different evidence classes.
- Reconciliation racing revoke/close: fence-first order; no new dispatch or delivery.
- Missing/deleted legacy row: never infer no provider call or zero cost.
- T4 revoke before authorization suppresses answer; ambiguous Telegram send becomes UNKNOWN.
- Delivery retry never calls the AI provider again.
- SQLite and PostgreSQL independent-connection parity, rollback and fault-injection tests.

The above are acceptance cases, not tests already authored or run.

## 8. Implementation sequence and gates

1. Owner/legal decisions for O203-06, D-05/O-113, D-08, provider evidence, currency, payload retention and delivery semantics.
2. Resolve G463/G467 local order conflict and publish one versioned lock/mutation contract.
3. Define AI ExternalOperation identity/fingerprint, typed provider evidence and project accounting event contract.
4. Define additive schema/migration and purpose-bound protocols.
5. Implement SQLite adapters and focused TDD tests.
6. Implement PostgreSQL adapters and independent-connection concurrency parity tests.
7. Migrate new `/ask` traffic to AI_DISPATCH → provider → AI_EVIDENCE → AI_DELIVERY, with fail-closed gate and no dual writes.
8. Migrate admin reconciliation to AI_EVIDENCE while preserving operator-attestation distinction.
9. Migrate lifecycle to evidence handoff before approved deletion.
10. Remove legacy helpers only after full runtime/test/maintenance caller inventory and explicit approval.

No production activation, database migration, provider call, Telegram call, Actions run, merge or deployment is part of these steps without separate authorization.

## 9. Final audit result

- Current `/ask` still has no durable provider invocation marker.
- Current provider usage/cost return type is insufficient as typed durable evidence.
- Current settlement and admin reconciliation remain legacy direct-storage paths without Authorization Fence.
- Current lifecycle deletion can erase the legacy AI request and reconciliation metadata.
- Current AI answer delivery is a direct Telegram send after a separate read-only check.
- G463 and G467 do not yet define one consistent T1/T3 local mutation order.
- Existing G42 accounting invariants and G463/G464/G467 purpose boundaries remain useful; they are not implementation proof.

**Status:** source audit and documentation reconciliation only. No source/schema/test/database/provider/Telegram/Actions/merge/deployment change or runtime verification was performed.
