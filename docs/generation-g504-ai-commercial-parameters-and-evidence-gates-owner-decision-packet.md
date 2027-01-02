# G504 — AI commercial parameters and evidence gates: owner decision packet

Date: 2026-12-31
Repository: `golenkov011/anti-poverty-bot`
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `a8803fc646c159b706b5ec8c2a8f0c58d7bb3fa6`
Type: documentation-only decision packet. No implementation, tests, schema, database or production permission.

Related: G42, G113, G114, G204, G208, G293, G294, G500–G503.

## 1. Purpose and decision status

This packet consolidates the remaining AI-specific owner inputs after the approved O292 decisions and the G501–G503 source/architecture audits.

Important distinction:
- **Already approved:** O292-06 / O203-06 policy principles recorded by G293.
- **Not approved by that record:** numerical commercial limits, budget currency/period, tariff evidence semantics, exact answer-payload delivery/retention choice, legal retention durations, or a final physical lock order.

G293 explicitly states that approval of policy does not create missing numerical values or prove provider/legal facts. This packet does not reopen approved policy and does not silently fill missing values.

## 2. Already approved policy — do not ask again

G293 records approval of O292-06 in the recommended wording:
1. Durable AI request identity exists before provider invocation.
2. User quota and global project spend cap are independent pre-invocation limits.
3. Quota and estimated project cost are reserved before provider invocation in the shared UoW.
4. Settlement is based on provider usage evidence.
5. Reservation is released only with proof that invocation never started.
6. Ambiguous provider outcomes retain reservation and enter UNKNOWN/NEEDS_REVIEW.
7. Pricing/policy version is fixed per request.
8. The Rq/Ac/U resource order must be deterministic and proven.

The current exact global order across Rq/Ac/U/B and all lifecycle writers is not yet proven. G294 explicitly leaves the internal Rq/Ac/U/B order open pending a full writer/lock graph and concurrency proof.

## 3. Owner input A — user request quotas

### Current source facts

G208 records the current code values:
- Helper: 10 requests;
- Premium: 30 requests;
- both plan descriptions state a 30-day subscription;
- current runtime period key is a calendar month.

This is source behavior, not a confirmed commercial promise. The calendar-month reset does not align reliably with a 30-day entitlement.

### Recommendation for owner review

- Keep the existing 10 / 30 values only as candidate starting values for Helper / Premium, not as approved production limits.
- Define each paid quota against the exact active subscription entitlement cycle, rather than a calendar month, if the 30-day entitlement model remains the product promise.
- Define the free-tier quota separately; do not infer it from Helper.
- Keep quota units separate from token usage, monetary cost and Telegram message delivery.
- A request is counted at the committed invocation marker. A confirmed pre-acceptance rejection may restore it only with trusted no-acceptance evidence. UNKNOWN remains held. Telegram delivery failure does not restore a quota unit after AI work has been performed.

### Owner input required

The owner must explicitly set:
- Free tier: `[N] requests per [period]`;
- Helper: `[N] requests per [period]`;
- Premium: `[N] requests per [period]`;
- cycle rule: exact entitlement cycle / calendar month / rolling window;
- treatment of grace periods, delayed renewal, refund, cancellation and expired entitlement.

No numeric value is inferred or made production default by this packet.

## 4. Owner input B — global project spend cap

### Approved policy

The project-wide provider spend cap is independent of every user's quota and is checked before invocation. When either limit is exhausted, a new provider call is not started. UNKNOWN exposure remains included in budget consumption.

### Recommendation for owner review

- Use a UTC calendar-month budget period for the initial commercial accounting period, unless a documented commercial reason requires a different period.
- Use integer minor units only; no floating-point money.
- Keep settled spend, open reservation and UNKNOWN exposure visible as separate values.
- Stop new AI invocations when the hard cap is reached; never silently overrun the cap.
- Add an operational warning at 80% of the cap as a candidate alert threshold. It must not change the hard-stop rule.
- Record actual confirmed cost even when it exceeds reservation or cap; create an over-budget incident rather than hiding or capping the cost.

### Owner input required

- Internal budget currency: RUB / other (explicitly state).
- Hard cap: `[amount]` per `[UTC calendar month / other period]`.
- Warning threshold: 80% / other / none.
- Who may change the cap and how a change is audited.

G42 proposes RUB minor units (kopecks) but explicitly says that this requires owner approval. Do not treat RUB as already approved.

## 5. Owner input C — provider usage and tariff evidence

### Current source facts

G500 found:
- The adapter reads token usage fields from the provider response when present.
- It computes a local amount using a local model-price table.
- If usage is missing or unusable, it falls back to the full reservation.
- The current price lookup uses model-name substring matching and does not bind price to an exact provider route, tariff version or effective interval.
- The current result does not preserve sufficient provenance to establish an authoritative provider invoice amount.

G501 therefore separates reservation estimate, local tariff calculation, provider-reported amount and provider billing confirmation.

### Recommendation for owner review

1. Permit automatic internal cost calculation only for an exact allowlisted tuple: provider, route, model, currency, tariff version and effective interval.
2. Treat provider-reported token usage plus the exact approved tariff as a **local calculated cost**, unless the provider's documented contract establishes that this is the authoritative settlement basis.
3. Label provider-reported monetary amount separately from an invoice/billing-confirmed amount.
4. Never label a local estimate or reservation as provider-confirmed billing.
5. If usage is missing, partial, contradictory, model-mismatched or unpriced, retain conservative exposure and send to reconciliation; do not silently settle at zero.
6. Do not retain prompts, answers, financial profiles, API keys or raw provider payloads in accounting evidence.
7. Use a provider/route allowlist. An arbitrary OpenAI-compatible base URL is not automatically eligible for cost settlement.

### Evidence required before implementation

- Official current tariff source for each enabled provider/model/route.
- Provider documentation for usage fields, units, meaning of zero, response-model semantics, billing currency and any rounding rules.
- Evidence of whether a provider usage response is sufficient for internal settlement or whether invoice/history reconciliation is required.
- Exact approved tariff version and effective date.
- Verified handling of missing usage and provider-side history availability.

No current tariff table in source is treated as verified vendor pricing by this packet.

## 6. Owner/legal input D — AI evidence and retention

### Already approved principles

O292-12 approves data minimization:
- retain only minimum quota/cost/consent/dispute evidence;
- do not retain prompt/output/chat content in billing/audit records without a separately justified basis;
- retain UNKNOWN evidence only through an approved reconciliation/retention window.

O292-14 requires category-based deletion, blocking future provider effects before deletion, and legal hold only on a specific verified basis with bounded scope, period and access control.

### Recommendation for owner/legal review

For the AI accounting/evidence category, review each proposed field individually:
- opaque internal operation identity;
- provider and route identifiers;
- requested/reported model;
- token counts and completeness marker;
- tariff/calculation version;
- amount and currency with provenance;
- provider response/billing correlation reference, if necessary;
- event timestamps and verifier version.

For every field, record purpose, necessity, subject-linkability, access roles, read/write path, retention trigger, legal duration, deletion/unlink method and backup behavior.

Do not approve indefinite retention. Do not assume that an opaque or HMAC-derived identifier is automatically anonymous.

### Required legal evidence

Qualified legal review must establish the actual operator, applicable jurisdiction, processing basis, provider/data-region constraints, retention periods, subject rights, legal-hold basis and backup/provider-copy treatment. G113/G114 and O-113 remain the governing unresolved registers.

No retention duration or legal basis is proposed here.

## 7. Owner input E — answer delivery after provider success

### Approved boundaries

- Provider invocation, provider cost accounting and Telegram answer delivery are separate events.
- If provider work has been performed, Telegram delivery failure does not automatically restore the user's quota.
- Revoke/close after the invocation marker blocks answer delivery but does not erase the minimum evidence required to resolve the provider cost.
- Reconciliation must not repeat the provider call.

### Open design choice

The current live route has no durable answer-delivery receipt or redelivery state. A reliable retry without another provider call requires retaining the generated answer until delivery is resolved. That answer is user financial content, not merely billing metadata.

### Recommendation for owner/legal review

Do not persist prompt/answer content in the accounting ledger. Before adding a durable delivery outbox, decide whether a separately protected, purpose-limited, short-lived answer payload is legally and operationally justified.

Two viable policies:

**D1 — no durable answer payload**
- No answer text is retained for automatic redelivery.
- If Telegram delivery fails after provider success, the quota remains consumed and the answer is not automatically regenerated or resent.
- The user may initiate a new request under normal quota rules.
- Lowest retained-content exposure, but weaker delivery recovery.

**D2 — bounded protected delivery payload**
- Store the answer only in a dedicated delivery store, encrypted and access-restricted, separate from billing/audit.
- Define an explicit short retention trigger and expiry, purge on delivery or expiry, and block delivery after revoke/close.
- Retry Telegram delivery only; never call the AI provider again.
- Requires qualified legal approval, exact retention policy, encryption/key ownership, access audit and fault-injection tests before implementation.

Recommendation: keep D1 as the safe default until D2 has explicit legal and owner approval. This is a proposed default, not an already approved product decision.

## 8. Technical proof gates — engineering responsibility, not owner checkbox

The following cannot be solved by an owner preference alone:
- reconcile G463/G467 lock-order conflicts with the full source-backed wait-for graph;
- include every Rq/Ac/U/B writer, revoke, account close, admin reconciliation, settlement and cleanup path;
- specify physical lock identity/mode, SQL row/index/advisory-lock mapping and transaction boundaries;
- prove same-session atomicity for reserve + invocation marker;
- implement SQLite and PostgreSQL capability parity;
- test concurrent reserve/revoke/close/settlement with independent connections;
- prove provider network I/O occurs only after dispatch transaction commit;
- prove UNKNOWN cannot be released by TTL, worker restart or lease expiry.

No lock order is declared proven by G501–G504.

## 9. Decision register

| ID | Input / gate | Current status | Who closes it |
|---|---|---|---|
| A1 | Free/Helper/Premium quota numbers | OPEN | Project owner |
| A2 | Quota cycle and renewal edge cases | OPEN for exact commercial values/period mapping | Project owner + engineering evidence |
| B1 | Internal budget currency | OPEN | Project owner |
| B2 | Global spend cap and period | OPEN | Project owner |
| B3 | Warning threshold | OPEN | Project owner |
| C1 | Exact provider/model/route tariff registry | EVIDENCE REQUIRED | Engineering + provider documentation |
| C2 | Usage response as settlement basis | EVIDENCE REQUIRED | Provider documentation + owner policy |
| C3 | Missing/partial usage and provider history | EVIDENCE REQUIRED | Engineering + provider documentation |
| D1 | AI evidence field purposes and legal retention | OPEN | Qualified legal reviewer + project owner |
| E1 | Answer delivery policy D1 or D2 | OPEN | Project owner; D2 also legal/security review |
| T1 | Final lock graph and adapter parity | NOT PROVEN | Engineering + tests |
| T2 | Source implementation approval | NOT GRANTED | Separate explicit owner approval |
| T3 | Schema/DDL/migration approval | NOT GRANTED | Separate explicit owner approval |
| T4 | Runtime/production/Telegram/provider approval | NOT GRANTED | Separate explicit owner approval |

## 10. What this packet does and does not authorize

It is a decision aid only. It does not:
- change approved O292-01..14;
- set production quota or spend-cap values;
- validate any provider tariff;
- make a legal determination or set a retention duration;
- authorize prompt/answer persistence;
- approve a final global lock order;
- authorize source code, tests, DDL, migrations, database changes, provider calls, Telegram calls, Actions, production configuration, merge or deployment.

## 11. Recommended next sequence

1. Close owner inputs A, B and E, without changing the already-approved O292 policy.
2. Obtain provider documentation for C and qualified legal review for D.
3. Produce the final source-backed wait-for graph and transaction acceptance contract.
4. Prepare a bounded AI implementation work package with exact files, methods, tests, rollback and SQLite/PostgreSQL parity requirements.
5. Obtain separate approval for implementation and test authoring/execution before changing runtime behavior.

**Conclusion:** the policy foundation is approved. The remaining blockers are now finite and explicit: commercial numbers, verified provider evidence, legal retention, answer-payload delivery choice and technical concurrency proof.
