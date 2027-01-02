# G208 — AI Quota Semantics Owner Decision Packet

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only; product/technical decision proposal, not approved implementation.  
**Decision requested:** resolve O203-06 at policy level.  
**Related:** G199, G200, G201, G203–G207.

## 1. Decision required

Choose what consumes one AI request from the user's plan quota, and what happens when the provider result or Telegram delivery is uncertain.

This is not only a counter implementation detail. It affects:
- what the paid plan promises;
- when quota is reserved and consumed;
- whether a confirmed provider rejection restores quota;
- how timeouts and crashes are handled;
- whether an answer that was generated but not delivered consumes quota;
- how subscription renewals reset the quota.

G204 correctly records O203-06 as unresolved because G203 did not specify a complete policy. G208 supplies explicit alternatives and a recommended default; it does not choose on the owner's behalf.

## 2. Current source behavior

Verified source baseline:

- `commercial.py` defines Helper quota = 10 and Premium quota = 30.
- Both plans are described as subscriptions for 30 days.
- `/ask` computes `reservation_period = utc_now().strftime("%Y-%m")` and passes it to `begin_ai_request()`.
- `begin_ai_request()` increments `ai_usage.request_count` when it creates a reservation, before provider I/O.
- `_finish_ai_request(status="failed")` releases reserved cost but does not decrement `request_count`.
- `/ask` does not call `fail_ai_request_by_id()` on a provider exception. It leaves the request reserved for manual reconciliation because the provider may have accepted it.
- After provider success, the request is settled before Telegram answer delivery. If settlement fails, the answer is not sent. If settlement succeeds but Telegram delivery fails, the current handler has no durable answer-delivery receipt or redelivery state.
- The current quota period is a calendar month, while the paid plan period is 30 days. A subscription crossing a calendar-month boundary can therefore encounter a quota reset that is not aligned with its 30-day subscription cycle.

This is the current implementation behavior, not an approved product promise. It is not evidence that the present quota behavior is correct or user-visible wording is complete.

## 3. Decision dimensions

A complete policy must define four independent moments:

1. **Reservation:** temporarily hold one quota unit and the maximum estimated cost before provider dispatch.
2. **Invocation authorization:** persist the durable marker that permits one provider call.
3. **Consumption:** count the request against the paid plan quota.
4. **Delivery:** send the generated answer to Telegram; delivery is distinct from provider work.

Do not collapse quota units, provider cost, and message delivery into one counter. They measure different things.

## 4. Options

### Option A — Consume at reservation

- Quota is consumed as soon as the request is reserved.
- Any failure after reservation consumes the unit unless an operator manually reverses it.
- Simplest counter behavior; closest to current `request_count` behavior.
- Disadvantage: users can lose quota for a request that never reached the provider, including a crash before invocation.

**Assessment:** simplest but unfair for confirmed pre-dispatch failures; not recommended as the final paid-plan promise.

### Option B — Consume at durable provider-invocation marker (recommended)

- Reservation holds quota and estimated cost but does not yet permanently consume the unit.
- The invocation marker is committed only after the user fence, privacy consent, AI consent, lifecycle state, subscription, plan and budget have been revalidated.
- The quota unit becomes consumed when that durable marker commits.
- After marker commit, the system treats the provider call as potentially started:
  - confirmed provider success: unit remains consumed;
  - confirmed provider rejection/no acceptance: unit may be released only with authoritative evidence;
  - timeout, process crash or ambiguous provider result: unit remains held/consumed pending reconciliation; no automatic retry;
  - provider response received but local settlement fails: preserve the unit and evidence until reconciled;
  - answer generated but Telegram delivery fails: unit remains consumed because the AI work was performed; delivery recovery is a separate concern.
- If the system can prove that the marker was never committed, no quota unit is consumed.
- If marker committed but the process crashed before it is known whether the provider call started, do not release automatically.

**Assessment:** best balance between fair pre-dispatch handling and protection against free repeated provider calls. Aligns quota consumption with the durable authorization boundary in G206.

### Option C — Consume only after successful provider response

- Quota is consumed only when a successful provider response is received.
- Confirmed provider failures restore quota.
- Ambiguous timeouts must remain reserved until reconciled; otherwise users could repeatedly retry requests that may already have incurred provider cost.
- Answer delivery failure still consumes quota after provider success.
- Disadvantage: successful provider calls whose responses are lost before durable recording create difficult reconciliation and can temporarily undercount usage.

**Assessment:** attractive user experience but requires strong provider request correlation and authoritative usage evidence. Not recommended until provider evidence is reliable.

### Option D — Consume only after Telegram answer delivery

- Quota is consumed only when the answer is confirmed delivered.
- Provider calls that are billable but whose Telegram delivery fails would not consume quota.
- This separates product consumption from provider cost and creates an incentive/abuse gap.
- Requires durable answer storage and delivery receipts; even then provider costs remain independent.

**Assessment:** not recommended. It would make quota depend on Telegram delivery rather than AI service usage.

## 5. Recommended policy wording (Option B)

Recommended paid-plan rule:

> One AI request is counted when the service authorizes and records the start of sending that request to the external AI provider. A request that is definitely rejected before provider acceptance may be restored after verification. If the result is uncertain, the request remains reserved while the service checks what happened. Delivery problems in Telegram do not automatically restore a request that the AI provider has already processed.

This wording should be included in plan terms/help before commercial use and reviewed with the final privacy/payment/consumer terms. Do not promise that every uncertain request will be restored.

## 6. Quota cycle — separate required decision

The current code uses calendar-month `period`, but each paid plan is described as a 30-day subscription.

Choose one:

1. **Per subscription cycle (recommended):** quota resets at the exact 30-day paid entitlement renewal boundary. Requires a stable subscription-period identity and correct handling of delayed/renewed payments.
2. **Calendar month:** quota resets on the first day of each calendar month, regardless of subscription start. This is easy to explain technically but can give a new subscriber a much shorter first quota window or two quota windows in one 30-day subscription.
3. **Rolling 30 days:** quota is based on the trailing 30-day window. This requires timestamped per-request quota accounting and bounded query/index design.

G208 recommends Option 1 to match the explicit 30-day subscription promise. The period key must be derived from the exact active subscription entitlement cycle, not the current month or an unverified payment event.

## 7. Recommended combined selection

For a coherent paid-plan contract, G208 recommends:

- **Consumption point:** Option B — durable invocation marker.
- **Cycle:** Option 1 — exact 30-day subscription cycle.
- **Confirmed provider rejection:** release the quota unit only when the provider gateway can prove no acceptance.
- **Ambiguous provider result:** keep the unit reserved/consumed and reconcile; no blind retry.
- **Provider success + Telegram delivery failure:** quota remains consumed; delivery recovery is separate and must not repeat the provider call.
- **Pre-marker failure:** no quota consumption; release reservation with durable proof.
- **Cost accounting:** keep actual/reserved provider cost separate from quota count; do not infer actual provider billing from quota state.

This combined selection is a recommendation for owner approval, not a decision already made.

## 8. Required implementation consequences after approval

If the owner approves the combined recommendation, implementation design must include:

1. explicit quota state separate from provider cost reservation;
2. request record bound to exact subscription-cycle identity;
3. durable invocation marker tied to the captured authorization-fence version;
4. proof-bearing release for confirmed-not-started or confirmed-not-accepted cases;
5. UNKNOWN/NEEDS_REVIEW for ambiguous provider outcomes;
6. no automatic provider retry after marker;
7. separate answer-delivery state and Telegram receipt;
8. AI evidence-only completion after revoke/close, without new dispatch or answer delivery;
9. quota-cycle behavior for renewals, delayed payments, refunds, cancellation, expiry and account close;
10. migration/backfill policy for existing calendar-month `ai_usage` rows, without guessing old subscription-cycle ownership.

Do not implement the migration until D-01/D-02/D-05/D-08/D-09/D-10 and O-113 retention/legal prerequisites are resolved.

## 9. Acceptance cases

- Q208-01: no quota consumed if reservation fails before durable invocation marker.
- Q208-02: exactly one quota unit consumed for one committed invocation marker.
- Q208-03: duplicate marker/retry cannot consume a second unit for the same request.
- Q208-04: confirmed provider rejection restores quota only with trusted no-acceptance evidence.
- Q208-05: ambiguous timeout remains held/consumed and cannot be auto-retried.
- Q208-06: process crash after marker cannot release quota without durable proof.
- Q208-07: provider success consumes quota even if Telegram answer delivery fails.
- Q208-08: answer delivery retry never calls the AI provider again.
- Q208-09: subscription renewal creates the next exact quota cycle once, idempotently.
- Q208-10: calendar-month boundary does not reset a per-subscription-cycle quota.
- Q208-11: delayed payment after close does not create a new quota cycle or entitlement.
- Q208-12: refund/cancellation does not retroactively erase evidence of already-consumed provider usage.
- Q208-13: revoke before marker prevents provider dispatch and quota consumption.
- Q208-14: revoke after marker blocks answer delivery but allows evidence-only accounting completion.
- Q208-15: independent PostgreSQL connections cannot double-consume or release the same quota unit.
- Q208-16: SQLite and PostgreSQL produce equivalent quota outcomes.

## 10. Owner response required

Please choose one response:

- **APPROVE:** Option B consumption point + per-subscription-cycle reset (Option 1), including the rules in sections 5 and 7.
- **AMEND:** approve with specific changes.
- **DEFER:** keep O203-06 open; no AI quota implementation.

No other source/schema/test/provider behavior is authorized by this decision packet.

## 11. Non-actions

No source or test files changed. No tests, compile, Actions, schema, database/Neon, Telegram/provider APIs, production, deployment, merge or PR workflow operations were performed.
