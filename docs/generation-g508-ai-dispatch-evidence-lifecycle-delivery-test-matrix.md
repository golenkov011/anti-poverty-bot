# G508 — AI dispatch, evidence, lifecycle and delivery concurrency test matrix

- Date: 2026-12-31
- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Source baseline: `ff6ec5dd60635cab4c510a8a4ac8211e23ebbfb6` (G507)
- Related contracts: G201, G293, G464, G467, G496–G501, G506, G507.
- Status: documentation-only test design; no source, test, SQL, schema or migration authorization.
- Purpose: define observable invariants, deterministic concurrency scenarios, backend parity gates and safe legacy cutover checks before implementation of AI_DISPATCH, AI_EVIDENCE and AI_DELIVERY.

## 1. Executive result

The test suite for the future AI lifecycle must prove the boundary between local authorization and external side effects. A test that only asserts the final `ai_requests.status` is insufficient.

The minimum proof has five parts:

1. **T1 reserve:** one durable request identity and one reservation are created atomically with current consent/fence/entitlement checks and independent user/project limits.
2. **T2 invocation marker:** the exact request crosses a durable, fenced invocation boundary before any provider network call.
3. **T3 evidence:** success, confirmed no-send, timeout, crash and incomplete usage are represented without losing or fabricating cost evidence; every accounting event is idempotent.
4. **Lifecycle:** revoke/close blocks new work but preserves the minimum evidence for an operation whose invocation marker already committed.
5. **T4 delivery:** Telegram delivery is independent from provider invocation and cannot trigger a second AI call.

These are contract invariants. They do not select unresolved quota numbers, budget cap, retention duration, provider tariff, currency/FX policy, operator-attestation authority or answer-payload policy.

## 2. Test harness requirements

### 2.1 No live external calls

- Provider tests use a fake adapter with scripted responses and a call counter.
- Telegram tests use a fake sender with scripted success, confirmed failure and ambiguous outcome.
- No production API keys, provider endpoints, Telegram tokens, real user questions or real financial profiles enter fixtures.
- A fake must expose explicit barriers at: before T1 commit, after T1 commit, before T2 commit, after T2 commit/before provider invocation, after provider response/before T3 commit, after T3 commit/before T4 authorization, and after T4 authorization/before Telegram send.

### 2.2 Deterministic concurrency

- Use two or more independent database connections and separate worker tasks/processes.
- Use explicit barrier/latch coordination; do not rely on `sleep()`, scheduler luck or repeated stress runs as the only evidence.
- Record transaction begin, resource acquisition, SQL lock/CAS, commit/rollback, external-call start/end and operation state transitions in test-only instrumentation.
- Assert both final state and the history of side-effect calls.
- Each concurrency test must have a bounded timeout and clean up its isolated database.
- For PostgreSQL, use real independent connections and the actual production capability builder. A fake builder or session-shell test does not count as adapter parity.
- For SQLite, use independent connections to the same isolated database and explicitly account for `BEGIN IMMEDIATE` database-wide writer serialization. Do not claim that SQLite proves PostgreSQL row-lock ordering.

### 2.3 Invariant-based fixtures

Quota and budget values must be injected from a test policy fixture. Tests must not hardcode unresolved production quota/cap numbers. Assertions should use relational outcomes: one reservation, no over-admission, exact-once settlement, no release on UNKNOWN, and actual cost preserved even when it exceeds reserve.

The canonical project-budget identity must include the complete G42 dimensions:
`(period, provider_code, model_route, currency_basis)`.
Do not let tests normalize away `currency_basis`.

## 3. T1 — reservation and authorization tests

| ID | Scenario / controlled event | Required assertions |
|---|---|---|
| T1-01 | Current fence, privacy consent, AI consent, lifecycle and entitlement all valid | Exactly one request identity, one user-quota reservation and one project-budget reservation are committed together; no provider call occurs in T1. |
| T1-02 | Missing Fence row or invalid/missing authorization generation | Fail closed; no request, quota reservation, budget event or provider call. |
| T1-03 | Privacy consent absent/revoked | No dispatchable reservation is created. |
| T1-04 | AI consent absent/revoked | No dispatchable reservation is created. |
| T1-05 | Account is CLOSING/closed or Fence generation stale | T1 rejects; no quota/budget mutation. |
| T1-06 | Entitlement expires between handler preflight and T1 transaction | Transactional entitlement check wins; no reservation. |
| T1-07 | Two workers submit the same stable request identity concurrently | One canonical request and one reservation; second worker returns the same existing identity or a deterministic conflict, never a second chargeable request. |
| T1-08 | Two distinct requests contend for the last user quota slot | At most one succeeds under the approved quota policy; no over-admission. |
| T1-09 | Two distinct users contend for the last global project-budget capacity in the same complete budget key | At most the policy-permitted reservation succeeds; project bucket never exceeds its admission invariant. |
| T1-10 | Same period/provider/model but different currency basis | They are not merged into one budget bucket; currency mismatch cannot be silently netted. |
| T1-11 | T1 fails after writing one of request/quota/budget/operation components but before commit | Whole transaction rolls back; no partial request, quota, budget event or operation. |
| T1-12 | Commit result is uncertain to the caller | Caller does not blindly repeat T1 with a new identity; it resolves the original idempotency identity and observes exactly one committed or absent reservation. |

Additional invariant: user quota and project spend cap are independent limits. Passing one does not bypass the other. The exact policy version and tariff version used for the reservation are immutable for that request.

## 4. T2 — invocation marker and provider boundary

| ID | Scenario / controlled event | Required assertions |
|---|---|---|
| T2-01 | T2 rechecks current fence, consent, lifecycle, request state and exact operation | Invocation marker and operation RUNNING/started evidence commit before the fake provider call counter increments. |
| T2-02 | Revoke commits before T2 acquires/validates the fence | T2 is denied; provider call count remains zero. Reservation release is allowed only after durable proof no invocation marker committed. |
| T2-03 | T2 commits marker before revoke obtains the fence | Revoke blocks future dispatch but cannot erase or downgrade the started operation; it remains potentially billable. |
| T2-04 | Worker crashes before T2 commit | No provider call is permitted by the worker protocol; durable state remains pre-invocation. |
| T2-05 | Worker crashes after T2 commit but before provider call begins | State is UNKNOWN/potentially billable until trusted no-send proof exists; no automatic release or retry. |
| T2-06 | Worker pauses after T2 commit; revoke/close commits; worker resumes | Existing started operation is not dispatched again by a stale worker unless the exact fencing/lease contract authorizes the same single attempt; new requests remain blocked. |
| T2-07 | Two workers race to mark/start the same request | One marker/claim wins; provider fake is called at most once for that operation attempt. |
| T2-08 | Stale worker resumes after a newer fencing token is issued | Its conditional write and any prohibited dispatch are rejected; stale state cannot overwrite the current operation. |
| T2-09 | T2 transaction fails or rolls back | Provider call count remains zero. |
| T2-10 | Provider adapter is accidentally invoked inside an open DB transaction | Test instrumentation fails the test; no network I/O may occur while transaction/domain locks are held. |

The marker is a durable local boundary, not proof the provider received the request. A crash immediately after marker commit is UNKNOWN, not confirmed sent and not confirmed unsent.

## 5. T3 — provider outcome, evidence and accounting

| ID | Scenario / evidence | Required assertions |
|---|---|---|
| T3-01 | Provider returns a valid response with complete usage and exact approved provider/route/model/tariff | Typed response evidence is stored with provenance; any local calculation remains labelled as local calculation unless approved provider semantics establish authoritative billing. |
| T3-02 | Provider response has usage object absent | Usage is MISSING; amount is UNKNOWN or retained exposure per policy; reserve is not promoted to actual cost. |
| T3-03 | Usage object exists with explicit zero counters | Zero is distinguished from missing; no zero monetary charge is inferred without provider contract proof. |
| T3-04 | Only input or output token count is present | Usage is PARTIAL; no silent substitution of zero for the missing component. |
| T3-05 | Negative, non-integer, malformed or overflowing token values | Reject/mark evidence invalid or NEEDS_REVIEW; no accounting underflow/overflow or fabricated zero. |
| T3-06 | Provider-reported model differs from requested model | Exact tariff match fails closed unless a documented approved alias applies; evidence is not priced using a substring collision. |
| T3-07 | OpenAI-compatible endpoint is not on approved provider/route allowlist | No automatic tariff match or confirmed cost classification. |
| T3-08 | Currency or tariff version differs from the request snapshot | Reject automatic settlement; preserve exposure and route to review. |
| T3-09 | Provider returns an amount above reserved estimate | Record the truthful actual/provider-reported amount and separate overrun incident; never cap actual cost to reserve. |
| T3-10 | Provider timeout after request may have been accepted | Call outcome UNKNOWN; budget exposure remains consumed; no automatic provider retry or release. |
| T3-11 | Trusted transport/provider evidence proves request was not sent | Record typed no-effect evidence; release the exact reservation once. |
| T3-12 | Provider response is received, then T3 database commit fails | Provider is not called again; original operation remains unresolved/UNKNOWN until evidence is replayed idempotently. |
| T3-13 | Same provider evidence is delivered twice | One accounting event and one projection change; second application is a no-op or deterministic duplicate result. |
| T3-14 | Two workers settle the same operation concurrently | Exactly one terminal accounting transition; no double settlement or double release. |
| T3-15 | UNKNOWN later receives verified usage evidence | UNKNOWN transitions once to the verified accounting state; budget projection is corrected once, with provenance preserved. |
| T3-16 | UNKNOWN later receives authoritative no-charge evidence | Reservation released once; no provider call is repeated. |
| T3-17 | Conflicting evidence arrives after a terminal result | Move to NEEDS_REVIEW or preserve conflict evidence; never silently overwrite the original verified record. |
| T3-18 | Operator submits manual evidence without provider receipt | Classified OPERATOR_ATTESTED; never displayed or stored as PROVIDER_VERIFIED. Any financial adjustment remains behind separately approved authority policy. |
| T3-19 | T3 is attempted for a request without a committed invocation marker | Reject evidence completion for that request; do not synthesize a started operation from a legacy row. |
| T3-20 | Evidence completion occurs after revoke/close | Permit only the exact already-started operation; cannot create a request, reserve quota, dispatch, restore consent or deliver an answer. |
| T3-21 | User profile/diagnostic rows are deleted after valid lifecycle handoff | Project accounting totals and minimum approved operation evidence remain internally consistent without retaining prompts, answers or raw profile. |
| T3-22 | Request is legacy `reserved` without invocation marker/evidence | Keep conservative legacy review state; do not auto-release, synthesize RUNNING ExternalOperation or silently adopt as a new canonical request. |

T3 must not use a generic “success/failure” flag to collapse call outcome, usage completeness, cost provenance and human-review evidence. Missing provider usage is not a bill of zero. UNKNOWN is not a release condition.

## 6. Revoke, privacy deletion and account-close races

Each race below must be tested with both transaction orderings controlled by barriers, not merely by running two coroutines repeatedly.

| ID | First transaction / event | Competing transaction / event | Required winner and postcondition |
|---|---|---|---|
| L-01 | Revoke commits before T1 | T1 attempts reservation | Revoke wins; no new request or reservation. |
| L-02 | T1 commits, T2 has not committed | Revoke commits before T2 | Revoke wins dispatch authorization; no provider call; reservation release only after durable not-started proof. |
| L-03 | T2 invocation marker commits | Revoke commits before provider response | Revoke blocks future work but exact started operation/evidence remains available for T3. |
| L-04 | Provider response received | Revoke/close commits before T3 | T3 can resolve only that exact started operation; no consent restoration or profile access. |
| L-05 | Account-close fence commits | New T1/T2 attempts | All new AI work is rejected. |
| L-06 | Account close enumerates unresolved operations | Concurrent T2 attempt | Fence serialization ensures either T2 marker wins first and operation is included in evidence handoff, or close wins and T2 is denied. |
| L-07 | T3 evidence completion commits | Cleanup starts | Cleanup may delete only approved user-data categories and must not remove project accounting event/projection or required minimum evidence. |
| L-08 | Cleanup attempts to delete a started UNKNOWN operation | T3 reconciliation is pending | Deletion is blocked or narrowed to approved purpose-limited evidence handoff; no unresolved evidence is erased. |
| L-09 | Full privacy revoke races AI-consent acceptance | Both use same fence | One linearized order; stale acceptance cannot recreate consent after revoke. |
| L-10 | Two close/revoke workers race | Both attempt Fence CAS | One valid transition; no stale worker can downgrade/reopen the fence. |

Assertions must cover both the final records and the absence of forbidden effects: provider calls, consent recreation, quota re-reservation, duplicate accounting, or loss of minimum evidence.

## 7. T4 — Telegram answer delivery

| ID | Scenario / controlled event | Required assertions |
|---|---|---|
| D-01 | Settled request, current fence/consent, one delivery authorization | Exactly one delivery intent/claim is created; provider call count remains unchanged. |
| D-02 | Revoke commits before T4 authorization | Delivery is suppressed; no Telegram send. |
| D-03 | T4 authorization commits, then revoke wins before Telegram send | Follow the explicitly approved send-boundary policy; stale delivery authorization must not bypass a newer fence. The linearization point must be explicit and tested. |
| D-04 | Telegram confirms successful send | Record one delivered result for the exact delivery occurrence. |
| D-05 | Telegram confirms send failure/no effect | Record confirmed failure; any retry follows the explicit Telegram no-effect/idempotency contract. |
| D-06 | Telegram send times out after possible acceptance | Delivery is UNKNOWN; do not blindly resend and do not call AI provider again. |
| D-07 | Worker retries a settled request after delivery UNKNOWN | Provider call count remains exactly one; retry/reconciliation concerns only the existing delivery operation. |
| D-08 | Duplicate delivery worker claims same occurrence | At most one active claim; fencing token prevents stale result overwrite. |
| D-09 | User has revoked consent or account is closing | Suppress delivery according to approved policy; settlement evidence remains unchanged. |
| D-10 | Answer payload retention decision is D1 (no durable answer payload) | No answer text appears in DB/audit/logs; tests assert the documented weaker guarantee for crash after generation but before send. |
| D-11 | Answer payload retention decision is later approved as D2 | Payload is encrypted/protected, access-purpose limited, bounded and deleted under the approved schedule; no raw prompt/profile or provider payload is added by implication. |

D-03 cannot be finalized until the owner-approved delivery linearization rule is selected. D-10 is the conservative current design recommendation; D2 remains blocked by legal/owner retention approval. No test should assume payload persistence by default.

## 8. Admin evidence reconciliation

| ID | Scenario | Required assertions |
|---|---|---|
| A-01 | Admin opens bounded pending queue | Only minimal permitted metadata; no prompt, answer, raw provider payload or financial profile. |
| A-02 | Two admins prepare/claim the same review | Claim is conditional, time-bounded and single-winner; stale claim cannot apply evidence. |
| A-03 | Operator attestation submitted | Evidence type remains OPERATOR_ATTESTED; provider verification fields remain absent. |
| A-04 | Provider-verified evidence submitted twice | Idempotent exact operation/evidence identity; one accounting effect. |
| A-05 | Review refers to a different request/user/operation | Reject cross-subject or cross-operation evidence binding. |
| A-06 | Reconciliation arrives after revoke/close | Exact existing started operation may be resolved through AI_EVIDENCE; no dispatch, consent or delivery capability becomes available. |
| A-07 | Admin tries to mark UNKNOWN as no-charge without trusted evidence | Reject; retain exposure and review state. |
| A-08 | Admin read-only queue races privacy revoke/close | Apply the approved purpose-bound read policy; no assumption that `dispatch_blocked` is a universal read prohibition. |

Admin authority, second-person approval, permitted adjustments and read-retention window remain explicit policy/legal gates. Do not infer them from the fact that an admin command already exists.

## 9. Lock order, rollback and backend parity tests

### 9.1 Transaction-purpose isolation

- `AI_DISPATCH` exposes T1/T2 only; it cannot settle, reconcile, mutate consent, delete user data or deliver.
- `AI_EVIDENCE` can resolve only an exact operation with a committed invocation marker; it cannot create requests, reserve budget, dispatch or deliver.
- `AI_DELIVERY` can authorize/record delivery only; it cannot invoke provider, change cost accounting, reserve quota or alter consent.
- `USER_DATA` retains consent/lifecycle ownership but cannot directly erase unresolved AI accounting evidence.
- Unsupported methods are absent from the capability object, not merely discouraged by handler conventions.

### 9.2 Lock and transaction proof

For each capability method, tests must record:
- transaction purpose and backend;
- Fence acquisition/CAS point;
- global budget serialization key and lock;
- exact request/confirmation/ExternalOperation/quota/accounting resources;
- row, unique-key, advisory or database-wide locks actually acquired;
- mutation order separately from lock-acquisition order;
- commit/rollback boundary;
- competing writer and reverse-edge scenario.

Do not encode G463/G505 candidate order as a test oracle until the complete source-to-SQL graph proves it. A passing test for one writer pair is not proof of global deadlock freedom.

### 9.3 SQLite proof

- Independent connections to one isolated SQLite database.
- Verify `BEGIN IMMEDIATE` serializes writers before capability SQL.
- Verify stale state/version CAS fails and transaction rollback removes all partial reservation/event writes.
- Explicitly label this as SQLite serialization proof only.

### 9.4 PostgreSQL proof

Before claiming PostgreSQL parity:
- implement the concrete AI capability builder and all SQL adapters for the three purposes;
- wire the actual application transaction manager/factory to them;
- test using independent connections and the production isolation/driver configuration;
- cover Fence vs period-budget lock, request vs confirmation vs ExternalOperation, revoke/close vs T2/T3, duplicate settlement and stale worker fencing;
- assert no deadlock and no partial commit under injected failures;
- verify the application still fails closed if any capability adapter is missing.

Legacy direct-storage PostgreSQL tests do not satisfy these requirements. Until this gate passes, live PostgreSQL AI must remain explicitly unavailable/fail-closed.

## 10. Legacy cutover regression gates

Before replacing the live /ask/admin helpers:

1. Legacy `reserved` rows remain conservative and unresolved unless trusted evidence or separately approved operator review resolves them.
2. No synthetic RUNNING ExternalOperation is created for a legacy request lacking a durable marker.
3. No legacy reservation is auto-released because of age, worker restart, missing row or absent provider response.
4. New requests are written to one canonical path only; no dual write to old and new ledgers.
5. Live /ask denial release and success settlement migrate together to AI_EVIDENCE ownership.
6. Admin queue/prepare/claim/reconcile migrate while preserving provider-verified versus operator-attested distinctions.
7. Old helpers remain until full current-head callsite, import, script, migration and test dependency scans pass.
8. Tests that currently exercise legacy direct-storage behavior are replaced only after equivalent new-path coverage exists.
9. Cutover is reversible only through an explicitly designed compatibility boundary; never by replaying a possibly invoked legacy request as a new provider call.

## 11. Test execution order and acceptance gates

| Stage | Test package | Acceptance condition |
|---|---|---|
| P0 | Pure state/evidence transition tests | All state transitions and forbidden transitions are deterministic and idempotent. |
| P1 | Provider evidence parser/tariff verifier tests | Missing, partial, zero, mismatch and unapproved route are never misclassified as confirmed billing. |
| P2 | SQLite AI_DISPATCH/AI_EVIDENCE/AI_DELIVERY capability tests | Atomicity, purpose isolation, Fence semantics and exact-once events pass. |
| P3 | SQLite deterministic race tests | All T2/revoke/close/T3/T4 interleavings pass with controlled barriers. |
| P4 | PostgreSQL adapter + independent-connection suite | Real production builder and lock graph pass; otherwise PG stays fail-closed. |
| P5 | Handler/provider/Telegram fake integration | No duplicate provider calls, no duplicate accounting, no unauthorized delivery. |
| P6 | Legacy cutover suite | Old rows preserved conservatively; new path has no dual writes; old helper retirement is proven safe. |
| P7 | Full regression/security suite | Existing payments, reminders, consent, close and privacy invariants remain intact. |

A stage is not accepted by documentation alone. The code, tests, executed results and reviewed commit must all exist before its gate can be marked passed.

## 12. Open decisions and explicit non-decisions

This matrix intentionally does not choose:
- numeric free/paid quotas or global spend cap/period (G293/G504);
- final budget currency/FX basis and rounding;
- provider list, route allowlist and tariff evidence sufficiency;
- legal purpose, minimum retained linkage and duration (D-05/O-113/G114);
- whether operator attestation may adjust accounting and required approval count;
- D1 vs D2 answer-payload retention (D1 remains the conservative recommendation pending approval);
- exact T4 send linearization and duplicate-send policy;
- exact budget-overrun action;
- final physical schema or global lock order.

Do not block pure state-machine/test-harness design on these values, but do not hardcode them or claim production readiness without them.

## 13. Implementation boundary

G508 is a test-design artifact only. It authorizes no code changes, test changes, SQL, schema, migrations, database operations, provider/Telegram calls, GitHub Actions, production configuration, merge or deployment. The next implementation step requires a separate approved, bounded work package and the relevant owner/legal decisions. Existing approved policy contracts remain in force; this document does not expand them.

## 14. Verification boundary

- Baseline source and contracts inspected at branch HEAD `ff6ec5dd60635cab4c510a8a4ac8211e23ebbfb6`.
- No tests were run.
- No local/production database was accessed.
- No provider or Telegram call was made.
- No source, test, SQL, schema or migration was modified.
- No Actions, merge or deployment was triggered.
