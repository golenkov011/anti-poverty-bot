# G211 — AI quota, global budget, deletion and period-boundary static contract

**Status:** documentation and static source review only  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Source baseline:** `commercial_storage.py` blob `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`; `commercial.py` blob `7b5fdc0f84917926f5acb73321ba3a35fba60907`; `ai_assistant.py` blob `09dde00bc9ecdabc917d8b17958996670fce72e0`.  
**Scope exclusions:** no source/test/schema/migration changes; no compile or test execution; no Actions, DB/Neon, provider/Telegram API, production, deployment, merge or PR workflow operations.

## 1. Purpose

This document consolidates the currently verified source behavior and defines the minimum separation required between (a) a user's commercial AI entitlement/quota, (b) the project's global AI request/cost ceiling, and (c) the durable evidence needed to account for provider work that may outlive consent revocation or account deletion.

It does **not** choose the unresolved owner policy O203-06. In particular, it does not approve whether a definitive provider failure restores a user's request allowance, nor does it approve the proposed rolling 30-day quota cycle.

## 2. Verified current behavior

### 2.1 Commercial entitlement and user quota

`commercial.py` defines two plans:
- Helper: quota value 10; subscription description says 30 days.
- Premium: quota value 30; subscription description says 30 days, while the plan's financial-action horizon is 90 days.

The `/ask` handler reads the current subscription plan, selects `PLANS[plan]["quota"]`, and passes that limit to `begin_ai_request()`. It explicitly sets `reservation_period = utc_now().strftime("%Y-%m")`. Therefore the effective quota bucket is a UTC calendar month, not a subscription-anchored 30-day cycle. The plan description and current quota implementation do not describe the same period semantics.

### 2.2 User quota and project-wide limits share one aggregate table

`ai_usage` is keyed by `(user_id, period)` and stores:
- `request_count`;
- `input_tokens` and `output_tokens`;
- `cost_kopecks`.

`begin_ai_request()` serializes reservations by the supplied period (PostgreSQL advisory transaction lock; SQLite `BEGIN IMMEDIATE`). It sums `request_count` and `cost_kopecks` across all users for that period to enforce the global request limit and global budget, then checks the individual user's `request_count` against their plan limit. The same user-owned rows therefore serve both per-user quota and project-wide accounting.

### 2.3 Request lifecycle and quota semantics are not yet identical

`begin_ai_request()` increments `request_count` and adds the estimated cost reservation before provider invocation, while inserting `ai_requests(status='reserved')`.

`_finish_ai_request(status='failed')` removes the reserved cost from `ai_usage` and marks the request failed, but does **not** decrement `request_count`. A confirmed failure therefore releases reserved money but still consumes one request-count unit. This is an implementation fact, not an approved product rule.

On a provider exception, `commercial.py` intentionally leaves the request reserved for manual reconciliation because a timeout may occur after provider acceptance. The handler does not distinguish a definitive provider rejection from an ambiguous result at this call boundary.

On provider success, the request is settled before `message.answer(answer)`. The database has no separate durable answer-delivery state in the inspected path. If Telegram delivery fails after settlement, the provider usage remains charged and the request count remains consumed, but the code has no delivery receipt/retry ledger.

### 2.4 Deletion removes the same rows used for global accounting

Both `revoke_privacy_consent()` and `delete_account_data()` delete the user's `ai_usage` and `ai_requests` rows, along with associated AI reconciliation confirmation rows. Because global limits are calculated by summing `ai_usage`, deleting one user's rows also decreases the project's recorded monthly request total and cost total. Account deletion separately retains payment ledger records, but the AI aggregate has no corresponding independent retained accounting ledger.

This creates two distinct risks:
1. global budget/request totals can be understated after user-data deletion;
2. if an AI provider operation is still in flight or has an ambiguous result, deleting its request row can remove the local evidence needed to settle or reconcile the reservation.

### 2.5 Legacy quota functions remain in the source

`reserve_ai_request()`, `settle_ai_request()`, `consume_ai_quota()`, `can_spend_ai_budget()`, and `record_ai_cost()` remain defined. The inspected active `/ask` path uses `begin_ai_request()` and `settle_ai_request_by_id()`. This document does not establish that the legacy functions have no callers elsewhere; a complete callsite inventory is still required before any removal or deprecation.

## 3. Required separation of accounting domains

The target design must keep three independently governed records:

| Domain | Required purpose | Deletion behavior |
|---|---|---|
| User entitlement/quota | Enforce the approved plan allowance for a particular subscription period | May be erased or detached according to approved privacy policy, after any in-flight operation is safely handed off |
| Project global budget ledger | Enforce global monthly request/cost ceilings independent of any one user's profile | Must not be reduced by deletion of a user's profile or per-user quota rows |
| Provider-operation evidence | Resolve reserved, running, settled, failed or ambiguous provider work and prevent double accounting | Minimal evidence must survive until outcome is final and the approved retention rule permits disposal |

The separation is logical first; it does not prescribe three physical tables. The implementation may use a global period aggregate plus a minimal operation ledger, provided all updates are atomic and the privacy boundary is explicit.

### 3.1 Global ledger invariants

- Global monthly request and cost ceilings are computed from project-owned accounting, not by summing rows that are deleted with individual users.
- A reservation increases the global reserved amount before the external provider call.
- A confirmed unbilled failure releases reserved cost only once.
- A settled operation replaces its reserve with actual cost only once.
- An ambiguous outcome remains reserved/unknown and continues to count against the safety ceiling until authoritative reconciliation.
- Deleting user profile, diagnostics, consent rows or per-user quota state must not decrease already incurred or still-reserved global spend.
- Global aggregates must be updated in the same transaction as the corresponding provider-operation transition; no external network call occurs inside that transaction.

### 3.2 Provider-operation evidence invariants

- Each provider attempt has a stable opaque operation/request identity and a unique idempotency boundary.
- The evidence record must distinguish at least RESERVED, invocation-started/possibly-sent, SETTLED, confirmed-unbilled FAILED, and UNKNOWN/NEEDS_REVIEW semantics. Exact vocabulary should align with the approved ExternalOperation design rather than introduce a competing journal.
- Once invocation may have started, a timeout is not proof of failure and must not automatically release reserved cost or request allowance.
- Reconciliation must bind to the exact operation and verified provider evidence; operator attestation alone must be labelled as such if no authoritative provider evidence exists.
- User-facing answer delivery is a separate lifecycle dimension. Delivery failure must not trigger another provider charge automatically.

## 4. Period model: decision remains open

Two clocks must remain separate:

1. **Global budget period:** UTC calendar month, unless the owner explicitly changes the project-level financial control policy.
2. **User quota period:** currently UTC calendar month in code; candidate alternatives are calendar month or a rolling/anchored 30-day subscription cycle.

A rolling 30-day model requires a stable anchor and explicit rules for:
- first activation;
- renewal and delayed recurring-payment recovery;
- plan changes/upgrades/downgrades;
- expiry and grace periods;
- overlapping or corrected subscription events;
- timezone and UTC boundary behavior;
- quota use while a payment event is pending or under review.

The current subscription row has `starts_at` and `expires_at`, but this static review does not establish that all renewal and recovery paths preserve a suitable immutable cycle anchor. Do not derive a cycle solely from the current mutable `starts_at` until all activation/recovery callsites are traced.

**No rolling 30-day period is approved by this document.** The current calendar-month behavior must not be silently changed during a storage refactor.

## 5. O203-06 owner policy questions preserved

The following choices require explicit owner approval before implementation:

1. Does a confirmed provider failure restore the user's request allowance, or does every accepted attempt consume one allowance?
2. Does the quota count provider invocations, completed provider responses, or successfully delivered Telegram answers? These are distinct events and should not be conflated.
3. Should user quota reset on UTC calendar-month boundaries or on a subscription-anchored rolling 30-day cycle?
4. If a request is ambiguous, should it reserve one allowance until reconciliation? Recommended safety posture: yes, without automatic release.
5. If the provider returns a completed answer but Telegram delivery fails, should the same answer be retried from durable delivery state without a second provider call? Recommended technical posture: yes, subject to approved retention and privacy controls.

The technical recommendation is to count an allowance at the durable invocation boundary, retain it for ambiguous outcomes, and never require a second provider invocation solely because Telegram delivery failed. Whether a definitive provider failure restores the allowance remains a product-owner choice.

## 6. Migration and acceptance sequence (design only)

1. Complete callsite inventory for all legacy quota functions and every AI usage mutation/deletion path.
2. Freeze the owner policy for quota semantics and period boundaries.
3. Define a minimal global-period accounting contract and provider-operation evidence contract, aligned with ExternalOperation and the approved transaction/UoW boundaries.
4. Define the close/revoke handoff: in-flight or ambiguous provider operations must be settled or preserved as minimal evidence before user-owned rows are erased.
5. Define SQLite and PostgreSQL transaction parity, unique constraints, lock order and concurrency behavior.
6. Only after separate authorization, implement adapters/schema/migration and caller changes.
7. Only after separate authorization, author/update tests; run them only with explicit execution permission.
8. Keep production, Neon, provider API, Telegram API and deployment gates separate.

### Acceptance cases

- Deleting a user's quota/profile rows does not reduce global monthly spend or request totals.
- A reservation is counted globally exactly once.
- A confirmed unbilled failure releases reserved cost exactly once.
- An ambiguous provider result retains reservation and blocks blind retry.
- A settled result replaces reserve with actual cost exactly once.
- Duplicate settlement/reconciliation cannot double-charge or release.
- User quota and global budget periods can differ without mixing aggregates.
- A subscription renewal or recovery cannot move a user's quota cycle backward or double-reset it.
- Revoke/account-delete racing with provider completion preserves the final billable evidence.
- Telegram answer-delivery failure does not invoke the AI provider a second time.
- SQLite and PostgreSQL produce equivalent outcomes under concurrent reservation, settlement and deletion.
- Legacy quota APIs have no unclassified active callers before deprecation.

## 7. Open blockers and explicit non-actions

- O203-06 remains unapproved; this document does not select the quota policy.
- G34 lifecycle decisions, D-01/D-02/D-04/D-05/D-08/D-09/D-10 and O-113 legal/retention decisions remain open as previously tracked.
- AI payload/consent alignment, provider billing evidence and retention authority remain unresolved.
- No source code, tests, schema, migration or database was changed.
- No compile, test execution, GitHub Actions, Neon/DB operation, Telegram/provider API call, production change, deployment, merge or PR workflow change was performed.
