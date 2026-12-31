# G509 — current AI test coverage delta and first executable package

- Date: 2026-12-31
- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Baseline HEAD: `b27e85c7894187252de6a8c3fa30c87f0aa4051a` (G508)
- Related: G464, G467, G498, G499, G500, G501, G506–G508.
- Scope: source inspection of current AI-related test files and current /ask implementation to map existing assertions to G508 requirements. Documentation only.

## 1. Executive conclusion

The repository has useful sequential tests for current SQLite consent, reservation, lifecycle deletion and admin reconciliation. It does not yet have tests proving the future durable invocation-marker/evidence architecture or its concurrency guarantees.

The most important test-quality finding is a likely stale handler test:
- `tests/test_commercial_privacy_gate.py::test_uncertain_ai_provider_failure_keeps_request_reservation_for_reconciliation` monkeypatches `commercial.begin_ai_request`;
- current `commercial.py` /ask code reserves through `_user_data_transaction_manager().user_data_unit_of_work()` and `uow.ai_consent.reserve_ai_request(...)`, not `begin_ai_request()`;
- current `commercial.py` imports the legacy settlement/release wrappers but does not import `begin_ai_request`;
- therefore the test's reservation spy does not observe the current live reservation call. The test should be treated as stale/invalid coverage until it is rewritten against the actual UoW path and executed. This is a source-level mismatch finding; no test was run and no failure result is claimed.

The existing test named `test_ai_reservations_serialize_global_quota_and_budget` in `tests/test_commercial_storage.py` exercises the legacy direct-storage helper, not the live `SQLiteUserDataAIConsentCapability.reserve_ai_request()` path. It must not be used as evidence that the current live UoW's reservation concurrency is proven.

## 2. Existing test inventory

### 2.1 `tests/test_ai_consent_uow.py` — 13 tests

Current useful coverage:
- lines 98–130: consent/entitlement gates and atomic request + usage reservation;
- lines 132–147: AI consent revoke prevents later reservation;
- lines 160–180: dispatch authorization is denied after AI revoke;
- lines 182–191: quota/budget unavailable fails closed;
- lines 193–199: Fence must be locked before AI capability;
- lines 201–219: expired entitlement denies dispatch;
- lines 221–234: blocked general fence prevents AI consent restoration;
- lines 241–309: answer delivery requires settled request and current consents; sequential denial after AI/privacy revoke and before settlement.

What it does not prove:
- concurrent interleaving between successful dispatch authorization and provider call;
- durable invocation marker, because current capability does not implement one;
- provider call count / no-call-before-marker;
- evidence-only completion after revoke/close;
- exact-once project accounting events;
- independent-connection PostgreSQL AI UoW;
- delivery claim, Telegram UNKNOWN or duplicate-send handling.

### 2.2 `tests/test_user_data_uow.py` — 31 tests

Current useful coverage:
- lines 285–316: privacy revoke blocks Fence and deletes configured product data while retaining payment evidence;
- lines 317–359: account close blocks Fence and deletes configured product data while retaining financial/payment ledger;
- lines 360–402: lifecycle requires Fence first and rolls back transition on deletion failure;
- lines 533–585: legacy-user fence creation and lifecycle transition precedence;
- lines 586–635: account-close fence commits before provider cancellation;
- lines 636–662: application wrapper uses shared UoW and fails closed when PostgreSQL adapter is absent;
- lines 663 onward: exact receipt validation and account-close behavior.

Critical gap:
- the privacy-revoke test currently asserts `ai_requests` and AI reconciliation confirmations are deleted.
- It does not seed a canonical started AI ExternalOperation or project accounting event, because those AI resources do not yet exist.
- It therefore cannot prove the future rule that unresolved started-operation evidence survives user-data deletion through a narrowly scoped lifecycle handoff.
- Do not simply change the existing deletion assertion to retain every AI row. Add the purpose-bound evidence handoff and category-specific retention behavior first, under the approved legal policy.

### 2.3 `tests/test_commercial_privacy_gate.py` — 5 tests

Current useful coverage:
- privacy consent blocks AI consent grant and AI question processing;
- one provider-failure test expects conservative reservation retention;
- paid follow-up requires privacy consent.

Coverage defect:
- `test_uncertain_ai_provider_failure_keeps_request_reservation_for_reconciliation` spies on obsolete `commercial.begin_ai_request` rather than the current live UoW reservation capability. It does not currently prove that the real live reservation is created and retained.
- Rewrite it to observe the real isolated USER_DATA capability/session or a narrow injected factory at the handler boundary. The fake provider should expose a call counter and return a typed ambiguous outcome after T2 exists.
- Until T2 is implemented, preserve the current behavior assertion that provider ambiguity does not release the existing reservation, but do not claim the marker/evidence semantics are covered.

### 2.4 `tests/test_commercial_handlers.py` — 157 tests

Current AI-specific coverage around lines 2950–3069:
- admin-only pending queue;
- bounded read-only reservation display;
- fail-closed storage error;
- exact request preparation;
- admin-only prepare/confirm;
- operator-attested failure applied once;
- negative token usage rejected before claim.

What it does not prove:
- database locking or transaction ordering;
- provider-verified versus operator-attested evidence at the storage boundary;
- concurrent admin claims from independent connections;
- evidence-only completion after revoke/close;
- provider retry suppression;
- Telegram answer delivery idempotency.

The handler tests use mocks for storage operations. They remain useful for UI/authorization behavior but are not storage-concurrency evidence.

### 2.5 `tests/test_postgres_transaction_session.py` — 29 tests

Current useful coverage:
- private connection/session lifecycle;
- exact capability builder type checking;
- commit/rollback/close at-most-once behavior;
- uncertain commit not retried;
- no connection property exposure;
- reminder PostgreSQL capability fails closed while adapter is absent.

What it does not prove:
- a concrete PostgreSQL AI capability builder;
- AI_DISPATCH, AI_EVIDENCE or AI_DELIVERY SQL;
- Authorization Fence / budget / request / operation lock ordering;
- independent-connection AI races.

A generic session shell and a test builder are not PostgreSQL AI adapter coverage.

### 2.6 `tests/test_commercial_storage.py` and `tests/test_postgres_integration.py`

Current legacy test clusters:
- `tests/test_commercial_storage.py:2204` — legacy direct-storage global quota/budget concurrency;
- lines 2536, 2897–2956 — legacy request reservation and exact-once settlement/release;
- lines 4074–4167 and 4909 — legacy manual reconciliation and a PostgreSQL request-before-confirmation lock assertion.
- `tests/test_postgres_integration.py` covers legacy direct-storage AI helpers, not the live PostgreSQL USER_DATA AI path.

Retain these tests until their behavior is deliberately migrated. Do not count them as coverage for AI_DISPATCH/AI_EVIDENCE capabilities.

## 3. G508 coverage status

| G508 area | Current evidence | Gap status |
|---|---|---|
| T1 consent/entitlement checks | Sequential SQLite UoW tests | Partial |
| T1 atomic request + user usage reserve | Existing SQLite UoW test | Partial; no project-owned accounting event |
| T1 concurrent global budget reservation | Legacy direct-storage helper test only | Missing for live UoW |
| T2 durable invocation marker | No current runtime marker | Missing |
| T2 marker-vs-revoke/close race | Sequential revoke/dispatch tests only | Missing |
| T2 provider call starts only after marker commit | No marker/call barrier test | Missing |
| T3 typed provider result / usage completeness | G500/G501 documentation only | Missing |
| T3 tariff exact-match/provenance | No dedicated AI provider test module found | Missing |
| T3 UNKNOWN and evidence replay | Legacy reservation is kept after provider exception; no durable canonical AI operation | Partial / legacy only |
| T3 exact-once project accounting | No project-owned AI accounting ledger in live path | Missing |
| T3 post-revoke evidence-only completion | No AI_EVIDENCE capability | Missing |
| Lifecycle evidence handoff | Existing tests delete AI request/usage rows | Missing for canonical started operation |
| T4 delivery claim and Telegram outcome | Sequential consent checks only | Missing |
| Admin reconciliation | Handler/storage legacy tests | Partial / legacy only |
| PostgreSQL AI adapter parity | Application factory fails closed; generic session tests exist | Missing |
| Legacy cutover safety | G467/G499 docs and legacy tests | Design/legacy coverage only |

## 4. First executable test package after implementation approval

Do not start by rewriting the whole handler or adding a large integration suite. The first implementation package should be a bounded pure-contract + SQLite AI_DISPATCH foundation, but only after its work package and exact files are separately approved.

### Package P0 — pure typed state/evidence rules

Candidate tests:
1. Provider call outcome is independent from usage completeness and cost evidence class.
2. Missing usage differs from explicit zero and partial usage.
3. Invalid token values fail closed.
4. Requested/reported model mismatch cannot inherit a tariff by substring.
5. Unapproved provider/route/currency/tariff version cannot be automatically settled.
6. Reservation estimate and local tariff calculation never become provider-confirmed billing by naming or conversion.
7. Actual cost above reserve remains truthful.
8. Operator attestation remains distinct from provider verification.
9. Duplicate evidence identity is idempotent; conflicting evidence routes to review.

No database, provider or Telegram calls. Exact production tariff/quota/currency values are not needed for pure parser/state tests.

### Package P1 — SQLite AI_DISPATCH foundation

Candidate coverage:
1. Purpose-bound capability type contains only T1/T2 operations.
2. Fence, current consent, lifecycle and entitlement are checked in the same transaction as reservation.
3. Stable request identity creates exactly one reservation and one project accounting reservation event.
4. Duplicate T1 identity is idempotent.
5. Distinct workers contending for user quota/global budget cannot over-admit.
6. T2 marker commits before provider adapter can be invoked.
7. Revoke before marker blocks provider call.
8. Marker before revoke preserves the exact started operation for T3.
9. Rollback at each injected write boundary leaves no partial reservation/event.
10. No provider I/O while transaction is open.

The test harness must use independent SQLite connections and deterministic barriers. The current SQLite global writer serialization must be named explicitly; these tests do not establish PostgreSQL lock order.

### Package P2 — SQLite AI_EVIDENCE and lifecycle handoff

Candidate coverage:
- success settlement with typed evidence;
- UNKNOWN on ambiguous outcome;
- release only on authoritative no-send/no-charge proof;
- duplicate/reordered evidence;
- exact-once project accounting;
- evidence completion after revoke/close for an exact started operation only;
- privacy/account deletion removes only approved user-data categories and preserves minimal project accounting evidence;
- legacy reserved rows remain in conservative review state.

### Package P3 — SQLite AI_DELIVERY

Candidate coverage:
- settled request only;
- current fence/consent authorization;
- one delivery occurrence/claim;
- confirmed send, confirmed no-send and UNKNOWN send;
- no provider retry from delivery retry;
- D1 no-answer-payload guarantee or D2 only after separate approval.

### Package P4 — PostgreSQL parity

Blocked until the concrete production AI capability builder, SQL adapters and lock graph exist. Then add independent-connection tests for every T1/T2/T3/T4 and lifecycle race that can use PostgreSQL row/advisory locks. Do not substitute legacy direct-storage tests.

## 5. Required repair to existing test before relying on it

`tests/test_commercial_privacy_gate.py::test_uncertain_ai_provider_failure_keeps_request_reservation_for_reconciliation` should be rewritten to match the current handler contract.

Current production path in `commercial.py`:
- reserve through `_user_data_transaction_manager().user_data_unit_of_work()` and `uow.ai_consent.reserve_ai_request(...)`;
- authorize through a second USER_DATA UoW;
- call `answer_financial_question()` outside the transaction;
- on provider exception, leave the reservation for reconciliation;
- on provider success, call legacy `settle_ai_request_by_id()`.

The existing test instead patches `commercial.begin_ai_request`, which is not imported by the current handler and is not the reservation call. Its `reservations` list therefore does not observe the real reservation boundary.

Recommended correction, after a separate test-change authorization:
- inject a fake transaction-manager factory or real temporary SQLite USER_DATA manager;
- seed the same consent/fence/entitlement state as the live handler;
- assert the actual `ai_requests` and `ai_usage` rows after a fake provider timeout;
- assert exactly one fake provider call;
- assert no settlement call occurred;
- assert the reservation remains unresolved;
- keep the assertion that raw provider exception content is not sent to the user.

This test repair must not pretend to cover the future invocation marker until T2 exists.

## 6. Implementation blockers remain unchanged

- G293 approved the O203-06 policy principles, but exact numerical user quotas and project cap/period remain unset.
- D-05/O-113/G114 legal purpose, minimal retained linkage and retention duration remain unresolved.
- Provider/route/tariff evidence sufficiency and currency basis remain unresolved.
- Operator-attestation adjustment authority remains unresolved.
- T4 send linearization and D1/D2 answer payload policy remain unresolved.
- Concrete PostgreSQL AI capability adapters and independent-connection proof do not exist.
- Final physical global lock order remains unproven.

These gates must not be converted into invented defaults.

## 7. Verification boundary

- Test definitions and current handler source were inspected at HEAD `b27e85c7894187252de6a8c3fa30c87f0aa4051a`.
- No tests were executed; no test failure is claimed.
- No source or test files were changed.
- No database, provider or Telegram call was made.
- No GitHub Actions, production configuration, merge or deployment was touched.
