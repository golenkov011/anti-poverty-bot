# G501 — Typed AI provider outcome and cost-evidence contract (candidate)

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `f0cc5f127a83d39fbfe76f32fa815d24e8aaace6`
Scope: contract-level design only. It separates provider-call outcome from cost-evidence provenance and defines candidate typed results for the future AI_EVIDENCE boundary. It does not approve physical schema, lock order, retention, tariff policy or runtime implementation.

Related contracts: G42, G201, G464, G467, G496–G500.

## 1. Problem statement

The current adapter returns one integer named `cost_kopecks`. That value may mean either:
- a local calculation from token counters returned in an OpenAI-compatible response; or
- the pre-call reservation estimate when usage is absent/zero.

The caller then passes either value to legacy settlement as `actual_cost_kopecks`. The current shape loses the provenance distinction.

A single `success / failed` result is also insufficient. A provider response may be received while its billable amount remains unknown; conversely, a timeout may leave both request outcome and billing outcome unknown.

**Contract requirement:** provider-call outcome, usage evidence, cost calculation and provider billing evidence are separate dimensions. No field or transition may silently promote one evidence class into another.

## 2. Four independent dimensions

### 2.1 Call outcome

Candidate enum:
- `NOT_STARTED`: no invocation marker was committed.
- `NOT_SENT_CONFIRMED`: a trusted transport/provider boundary proves the request was not sent.
- `RESPONSE_RECEIVED`: a provider response was received and validated.
- `OUTCOME_UNKNOWN`: request may have reached the provider, but no definitive response/effect is known.

`NOT_STARTED` is a local lifecycle fact, not a provider outcome. It must not be inferred from a missing legacy row.

### 2.2 Usage evidence

Candidate enum:
- `USAGE_REPORTED_COMPLETE`: provider response contains the documented usage fields required for this route.
- `USAGE_REPORTED_PARTIAL`: some usage fields exist, but required components are missing.
- `USAGE_MISSING`: response has no usage object or no usable usage counters.
- `USAGE_CONFLICTING`: response usage conflicts with later trusted evidence or violates route contract.
- `USAGE_NOT_APPLICABLE`: route contract explicitly has no token usage measure.

Zero tokens are not automatically equivalent to missing usage. The verifier must distinguish an explicit provider-reported zero from absent or malformed usage. Neither one alone proves a zero monetary charge unless the provider contract establishes that rule.

### 2.3 Cost calculation

Candidate enum:
- `RESERVATION_ESTIMATE`: conservative local estimate before dispatch.
- `LOCAL_TARIFF_CALCULATION`: calculated from usage counters and an exact locally approved tariff version.
- `PROVIDER_REPORTED_AMOUNT`: monetary amount explicitly returned by the provider, with documented currency/semantics.
- `PROVIDER_BILLING_CONFIRMED`: amount matched to authoritative provider billing evidence.
- `UNKNOWN_AMOUNT`: amount cannot currently be established.

These are not interchangeable. In particular:
- `RESERVATION_ESTIMATE` must never be passed as a provider-confirmed actual charge.
- `LOCAL_TARIFF_CALCULATION` remains a calculation unless the owner-approved provider contract says the response usage plus fixed tariff is the authoritative settlement basis.
- `PROVIDER_REPORTED_AMOUNT` is not automatically an invoice or final charge.
- `UNKNOWN_AMOUNT` retains conservative exposure; it is not zero.

### 2.4 Human review evidence

Candidate enum:
- `PROVIDER_VERIFIED`: evidence validated through a trusted provider evidence adapter.
- `OPERATOR_ATTESTED`: an authorized operator reports what was observed in the provider console; it remains a human attestation.
- `AMBIGUOUS`: conflicting, incomplete or unverifiable evidence.
- `NONE`: no evidence supplied.

Operator attestation must never be serialized, displayed or projected as provider verification. A separate owner-approved policy must define whether an attestation can authorize a manual accounting adjustment, by whom, with which second-person approval and audit trail.

## 3. Candidate typed result contract

The provider adapter should return a typed result instead of an unstructured tuple. The following is a logical interface, not approved Python code or a physical schema:

```text
ProviderCallResult
  operation_id                 opaque internal operation identity
  call_outcome                 NOT_SENT_CONFIRMED | RESPONSE_RECEIVED | OUTCOME_UNKNOWN
  provider_code                allowlisted provider identifier
  model_route                  allowlisted route identifier
  requested_model              exact configured model identifier
  reported_model               nullable provider response model
  usage_evidence
    status                     complete | partial | missing | conflicting | n/a
    input_tokens               nullable non-negative integer
    output_tokens              nullable non-negative integer
    source                     documented provider response field / other verified source
  cost_evidence
    class                      reservation_estimate | local_calculation |
                               provider_reported | billing_confirmed | unknown
    amount_minor               nullable non-negative integer
    currency                   nullable ISO currency code
    pricing_version            nullable immutable tariff revision
    calculation_version        nullable calculation algorithm revision
    evidence_reference         nullable opaque safe reference
  provider_correlation
    safe_reference             nullable approved opaque/HMAC reference
  observed_at                  timestamp
  verifier_version             immutable verifier contract revision
```

Constraints:
- No API key, authorization header, raw prompt, answer, full provider payload or raw profile may enter this result's durable accounting representation.
- Raw provider request/response IDs are not retained by default. Their use requires the approved D-05/O-113 purpose, access and retention decision. If a safe HMAC/reference is used, key version and rotation semantics must be defined separately.
- The adapter validates all provider fields at the boundary. Unknown provider/model/route/currency/tariff combinations fail closed for automatic monetary settlement.
- The provider result is evidence input, not a command to settle. AI_EVIDENCE verifies it against the exact already-started operation and applies idempotent state transitions.

## 4. Allowed outcome-to-accounting mapping

| Call outcome | Usage/cost evidence | Permitted accounting result |
|---|---|---|
| `NOT_STARTED` | no provider evidence | Reservation may be cancelled only while durable state proves invocation marker was never committed |
| `NOT_SENT_CONFIRMED` | trusted proof request was not sent | Release exposure exactly once, with a no-effect evidence record |
| `RESPONSE_RECEIVED` | complete usage + exact approved tariff | Record provider-reported usage and a local tariff calculation; final settled classification depends on the approved provider billing contract |
| `RESPONSE_RECEIVED` | provider supplies documented authoritative amount | Record provider-reported amount; settle only if source semantics and currency are verified |
| `RESPONSE_RECEIVED` | authoritative billing evidence matched | Settle confirmed billing amount exactly once |
| `RESPONSE_RECEIVED` | usage absent, partial, zero-ambiguous or tariff unknown | Keep unresolved exposure / NEEDS_REVIEW; do not convert reserve into actual spend |
| `OUTCOME_UNKNOWN` | no authoritative evidence | Move reserved exposure to UNKNOWN; no automatic release, retry or answer delivery |
| any | operator attestation only | Record as OPERATOR_ATTESTED; do not relabel provider-verified or automatically treat as a provider receipt |

A response being successfully generated does not by itself prove the exact amount charged. A provider usage response may be sufficient for operational cost estimation under a documented tariff, but the project must state that policy explicitly before calling it confirmed settlement.

## 5. Exact tariff matching

The current substring lookup in `_model_prices()` is not an acceptable final accounting contract.

A future tariff registry should match an exact tuple:
- provider code;
- approved route/base-URL identity (normalized and stripped of credentials/query secrets);
- exact requested model identifier or explicitly approved model alias;
- currency basis;
- input/output unit definitions;
- effective interval;
- immutable pricing version;
- rounding rule.

The provider-reported model must be validated against the route contract. A mismatch is not silently priced using the requested model's tariff; it becomes review/unknown unless an approved alias rule explicitly covers it.

A price change creates a new tariff version. Historical calculations retain the version used at the time and are never silently recalculated using today's price.

The registry must not accept arbitrary `openai_compatible` endpoints as priced merely because their model name contains a known substring.

## 6. State transition invariants

1. Only a committed invocation marker makes a provider operation potentially billable.
2. No network I/O occurs while a database transaction or domain lock is held.
3. Once invocation may have occurred, timeout/worker crash/lease expiry is UNKNOWN unless authoritative evidence resolves it.
4. UNKNOWN exposure remains in budget consumption until evidence moves it to confirmed usage or confirmed no-charge.
5. The same operation/evidence identity can affect project accounting at most once.
6. Actual confirmed cost may exceed reservation. Record the actual amount truthfully and create a separate overrun incident; never cap the recorded cost to the reserve.
7. User quota settlement is separate from project-wide provider accounting and remains blocked on O203-06 semantics.
8. Revoke/close may block new dispatch and delivery, but must not erase the minimum approved evidence required to resolve an already-started operation.
9. Evidence-only completion after revoke is limited to the exact operation that had a committed invocation marker. It cannot create new requests, dispatch work, restore consent or deliver an answer.
10. Provider reconciliation must never repeat the AI provider call or send a previous answer.

## 7. Required test matrix

Pure contract tests:
- absent usage object vs explicit zero usage;
- partial token usage;
- negative, malformed, overflowing or non-integer counters;
- requested/reported model mismatch;
- exact tariff match vs substring collision;
- unapproved route/base URL;
- currency mismatch and unknown pricing version;
- reservation estimate never promoted to billing-confirmed;
- operator attestation never promoted to provider verification;
- provider actual cost above reservation;
- duplicate evidence identity is idempotent;
- conflicting evidence moves to review rather than silently overwriting.

Integration/concurrency tests after capability adapters exist:
- invocation marker commit vs revoke/close;
- provider response received but AI_EVIDENCE commit fails;
- provider timeout after possible acceptance;
- duplicate settlement from worker retry;
- UNKNOWN followed by verified usage;
- UNKNOWN followed by verified no-charge;
- user profile deletion does not change project accounting totals;
- AI_EVIDENCE after fence block can resolve only the exact previously started operation;
- Telegram delivery remains independent and cannot trigger provider retry.

Use fake provider responses and isolated test databases. Do not make live provider calls in the test suite.

## 8. Decisions intentionally not made

This contract does not choose:
- whether provider-reported token usage plus a tariff is sufficient for final internal settlement;
- which provider and route/tariff combinations are commercially supported;
- the internal budget currency and FX source/rounding policy;
- the operator-attestation authority and approval count;
- retention duration and legal basis for correlation/evidence (D-05/O-113/D-10);
- user quota charging semantics (O203-06);
- the final global lock order or physical database schema;
- whether a generated answer may be retained for later Telegram delivery.

These are explicit owner/legal/architecture gates. This document does not approve DDL, runtime changes or production use.

## 9. Safe implementation order after gates close

1. Approve the provider route/tariff registry and the evidence classification semantics.
2. Define immutable typed domain objects and pure state transition functions.
3. Write failing unit tests for the evidence and tariff matrix.
4. Implement exact tariff matching and typed adapter output without changing live route behavior.
5. Add AI_EVIDENCE capability and project accounting persistence only after lock-order, retention and currency contracts are approved.
6. Migrate live settlement and admin reconciliation callsites.
7. Add independent-connection SQLite/PostgreSQL concurrency and fault-injection tests.
8. Enable the new path only behind a server-side fail-closed gate after full parity evidence.

## 10. Verification and non-actions

This is a candidate interface contract based on source and existing logical designs. It is not owner-approved and is not a claim that the current application implements it.

No source, tests, SQL/schema/migrations, DB, provider, Telegram, Actions, merge or deployment changes were made. No tests were run. The current live adapter and route behavior remain unchanged.
