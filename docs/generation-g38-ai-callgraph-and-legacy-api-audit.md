# G38 — AI call graph, reservation API split and lifecycle audit

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static source/test audit; no runtime imports, provider calls, DB, migration, tests or Actions executed.

## 1. Scope and exact source snapshot

Inspected exact branch readbacks:
- `commercial.py` — `09f496b1bf98b6ab05451ef1773a2513f8d98253`;
- `commercial_storage.py` — `b0a823cebfc5ed294a3828258175a1f857768c2e`;
- `ai_assistant.py` — `09dde00bc9ecdabc917d8b17958996670fce72e0`;
- `bot.py` — `e1e035661546697cdfb589c70104fbf21d64ebe9`;
- `tests/test_commercial_storage.py` — `f9cfeb133b3a77c2600144a380d71e53f92339d3`;
- `tests/test_commercial_handlers.py` — `23e88b21ca819ea82c266d9e340a70f0858154f9`;
- `tests/test_commercial_privacy_gate.py` — `082bf01bdcdae263fe4ba151eeb21096d8aef08c`;
- `tests/test_postgres_integration.py` — `a5f09c7499cfe40c19d5d898bd32f70011e9590d`;
- `docs/generation-g18-ai-reminder-integration-map.md` — `a39b8b935168329e38d4976a8ca1254e820d8f27`;
- `docs/ai-operations-readiness.md` — `4188c35a1a545e279af0b96a1a8888727e0d1241`.

This is a targeted static audit of the main runtime entrypoints, AI adapter, storage module and AI tests. It is not a formal whole-repository AST call graph and does not prove that no other dynamic/plugin caller exists.

## 2. Current canonical runtime path

### 2.1 User-facing /ask path

Observed call sequence in `commercial.py`:
1. Check primary privacy consent.
2. Parse question; check active paid subscription.
3. Check separate AI consent.
4. Require configured positive global request and ruble budget limits.
5. Check configured provider/model and tariff.
6. Read completed profile using `get_user(user_id)`; compute diagnostic summary.
7. Redact obvious direct identifiers in question and estimate maximum cost.
8. Call `begin_ai_request(user_id, tariff_quota, reserve_kopecks, period)`.
9. Await `answer_financial_question(question, summary)`.
10. On provider exception, leave the durable reservation `reserved` for manual review.
11. On provider success, call `settle_ai_request_by_id(request_id, tokens, actual_cost)`.
12. Send answer to Telegram only after settlement returns success.

No immutable `UserDataContext` or generation_id is passed through this sequence. The adapter receives no request_id.

### 2.2 Provider adapter

`ai_assistant.py`:
- builds `AsyncOpenAI` client from environment configuration;
- timeout is 20 seconds and `max_retries=0`;
- sends model, system/user messages and max output tokens to `chat.completions.create`;
- passes `x-data-logging-enabled=false` for the Yandex configuration;
- does not receive request_id/operation_id and does not pass a provider idempotency key or correlation ID;
- closes the client in `finally`;
- returns answer, usage token counts and calculated cost (or conservative reserve when usage is absent/zero).

G18 already describes the required provider-boundary contract. G38 confirms the current exact adapter implementation remains unchanged.

### 2.3 Operator reconciliation path

`commercial.py` exposes admin-only:
- `/ai_requests_pending` → `list_pending_ai_requests` (read-only);
- `/ai_request_review REQUEST_ID` → `prepare_ai_request_reconciliation`;
- `/confirm_ai_request ...` → `claim_ai_request_reconciliation`, then `reconcile_ai_request`.

The administrator must independently verify provider outcome/usage. No automatic provider usage-history lookup or reconciliation worker was found in the inspected runtime modules. The request remains pending when outcome is uncertain.

## 3. Storage API inventory — two incompatible generations

### 3.1 Current request-ledger API

| Function | Role | Durable request identity |
|---|---|---|
| `begin_ai_request` | atomically checks monthly global count/budget and user quota; increments `ai_usage`; inserts `ai_requests` row | yes, returns request_id |
| `_finish_ai_request` | locks/serializes exact request, adjusts matching usage reserve and transitions request | yes |
| `settle_ai_request_by_id` | settles one exact request | yes |
| `fail_ai_request_by_id` | releases one exact request only after known unbilled failure | yes |
| `list_pending_ai_requests` | lists reserved requests | yes |
| `prepare_ai_request_reconciliation` | prepares admin review for exact reserved request | yes |
| `claim_ai_request_reconciliation` | claims exact fresh confirmation for admin | yes |
| `reconcile_ai_request` | atomically settles/releases exact request and completes confirmation | yes |

This is the API imported by the current `commercial.py` handler and admin reconciliation handlers.

### 3.2 Legacy aggregate-only API

| Function | Behavior | Structural limitation |
|---|---|---|
| `reserve_ai_request` | increments user/month request_count and estimated cost in `ai_usage` | creates no `ai_requests` row or request ID |
| `settle_ai_request` | adjusts aggregate by user_id, reserve amount and period | no exact request identity, no terminal state, no idempotent request-level CAS |
| `consume_ai_quota` | increments request_count only | no cost reservation and no request ledger |
| `record_ai_cost` | adds token/cost totals to an existing user/month row | no request linkage, no reserve replacement, no proof an update affected one row |
| `can_spend_ai_budget` | reads SUM(cost_kopecks) and compares a requested reserve | check is separate from reservation; cannot alone serialize concurrent spend |

The inspected `commercial.py` imports the request-ledger API, not these legacy aggregate-only functions. The inspected `bot.py`, `main.py` and `ai_assistant.py` do not import the legacy functions. Their current known callsites are tests. This is a targeted runtime-entrypoint finding, not a guarantee about every dynamic or future caller.

The two APIs must not be mixed: a legacy reservation cannot be finalized through request-ledger settlement because it has no `ai_requests.request_id`; a request-ledger reservation must not be settled by a user-level aggregate function.

### 3.3 Consent API

- `set_ai_consent(user_id)` upserts one row in `ai_consents` with a timestamp.
- `has_ai_consent(user_id)` reads whether the row exists.
- `revoke_ai_consent(user_id)` deletes the row.
- `/ai_consent` checks primary privacy consent, then grants AI consent.
- `/ai_revoke` deletes AI consent only.
- Primary `/revoke_privacy` and account deletion remove AI consent and AI usage/request rows.

The current consent table is a mutable projection, not append-only grant/revoke evidence and has no explicit consent version field. G36/G37 decisions remain applicable.

## 4. Confirmed coupling and failure surfaces

### 4.1 Global spend is stored in user-owned aggregate rows

`begin_ai_request` sums `ai_usage.request_count` and `ai_usage.cost_kopecks` for the global monthly ceilings. Both privacy revoke and account deletion delete the user's `ai_usage` row. Therefore the deletion path can reduce the aggregate used by global budget/count enforcement. This is a static query/delete relationship, not an observed production incident.

### 4.2 Deletion can orphan a reserved request

Both privacy revoke and account deletion:
- delete `ai_request_reconciliation_confirmations` linked through `ai_requests`;
- delete `ai_usage` by user_id;
- delete `ai_requests` by user_id.

If a provider request is in flight or its outcome is unknown, the deletion transaction removes both the usage reserve and the request/reconciliation identity. Existing settlement/reconciliation functions deliberately fail closed if the exact matching reserve is missing or short. After deletion there is no local request row for the existing admin queue to reconcile.

Do not “fix” this by blocking privacy deletion indefinitely or retaining all user AI data. A bounded, minimized reconciliation/deletion protocol and separate global ledger are required.

### 4.3 AI-only consent revoke does not fence an in-flight call

`/ai_revoke` calls `revoke_ai_consent` and responds. It does not:
- acquire the generation lifecycle mutex;
- enumerate or fence already-reserved requests;
- cancel a provider request;
- prevent a previously authorized handler from continuing after its await;
- perform a final consent/generation check before answer delivery.

The current `/ask` flow checks consent before reservation, but no post-provider consent/generation fence is present before sending the answer. This is a race/design gap, not evidence that a specific user received a response after revocation.

### 4.4 The request ID is local only

The request_id exists in local `ai_requests`, but is not passed to `answer_financial_question` or provider request. No provider idempotency/correlation capability is established by current source. Never invent an HTTP header or assume safe retry.

## 5. Existing tests and explicit coverage gaps

Static test inventory found:
- concurrent global quota/budget contention test for legacy `reserve_ai_request`;
- legacy reserve/settle budget behavior tests;
- request-ledger settlement exactly once;
- request-ledger known-failure release exactly once;
- manual reconciliation success/failure, admin binding and confirmation expiry;
- settlement/reconciliation fail-closed when usage reserve is missing or short;
- handler test that uncertain provider failure retains reservation and does not settle;
- privacy gate tests that deny AI without primary consent and require AI consent before the provider call.

No tests were found in the inspected AI test files for:
- user deletion racing an outstanding reserved request;
- global budget/count invariance after deletion of a user's quota row;
- `/ai_revoke` racing reservation/provider call/answer delivery;
- primary privacy revoke between provider success and Telegram answer delivery;
- immutable generation context propagated through profile read → reservation → provider → settlement → delivery;
- provider correlation/idempotency behavior;
- recovery when the per-user usage row is removed but provider request remains billable;
- proof that legacy APIs have no remaining runtime callers across every module.

PostgreSQL test source adds two important clarifications:
- `test_postgres_ai_reservations_serialize_global_quota_and_budget` still exercises legacy `reserve_ai_request`; `test_postgres_ai_request_ledger_is_idempotent` separately exercises the newer ledger API. Both API generations therefore remain in the PostgreSQL test contract.
- `test_postgres_privacy_consent_can_be_accepted_and_revoked` and the account-deletion integration test explicitly assert that reserved `ai_requests` and their reconciliation confirmations are deleted. This confirms deletion behavior is currently encoded as expected behavior in tests, not merely an incidental implementation detail. The tests do not establish safe handling of a provider call already in flight.
- PostgreSQL integration imports and exercises request-ledger settlement/failure, but the inspected test module does not import or call `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation` or `reconcile_ai_request`. Manual reconciliation parity on PostgreSQL is therefore not demonstrated by the current test source.

Existing tests are source evidence only; none were executed in G38.

## 6. Required target contract

1. One canonical request-ledger API for all live AI calls; remove or explicitly deprecate aggregate-only APIs only after complete repository caller inventory and compatibility review.
2. Separate global provider spend/count ledger from generation-scoped user quota. Deleting a user's quota must not decrease global provider spend.
3. Every AI request captures one immutable `UserDataContext` and stable request/operation identity before reservation.
4. Reservation, external-operation lifecycle and accounting must have explicit transactional consistency/recovery rules; generic external journal must not double-count provider spend.
5. Provider adapter receives the stable local request identity. Add provider idempotency/correlation only if the selected provider explicitly documents support.
6. Revoke/delete fences new requests, enumerates outstanding requests and distinguishes proven-not-sent, in-flight, known outcome and UNKNOWN.
7. Provider result is settled/reconciled against global spend before answer delivery; final same-generation and consent fence occurs immediately before Telegram send.
8. Unknown provider outcome is not blindly retried or automatically released; retain only the minimum evidence necessary under an owner/legal-approved retention policy.
9. Define the independent AI-consent evidence lifecycle, including grant/revoke/version, retention, deletion and processor disclosure.

## 7. Decisions and gates

- D-02: key custody and minimized opaque correlation if reconciliation evidence must survive deletion.
- D-03: consent evidence and proof retention after revoke/delete.
- D-05: global budget ledger, quota split, provider reservation and unknown outcome semantics.
- D-08: isolated SQLite/PostgreSQL test strategy and independent-connection proof.
- D-09: backup TTL, restore order and deletion replay.
- D-10: operator/legal/accounting requirements and processor terms.
- G34 owner review remains a prerequisite before lifecycle typed implementation/adapters.
- G25 AI tables remain MIXED_QUARANTINE; no migration/backfill/DDL.
- Existing PostgreSQL deletion tests currently require removal of reserved AI request/reconciliation rows; changing this acceptance behavior requires an explicit revised lifecycle/deletion policy and updated tests, not an undocumented code change.
- Do not change production, Neon, Infrlo, provider settings, secrets, bot polling, deployment or PR workflow.
- No tests, Actions, provider calls or DB operations were executed.

## 8. Conclusion

G38 confirms the live handler currently uses the request-ledger API, while older aggregate-only APIs remain in the storage module and test suite. The principal release blockers are not just code duplication: user-data deletion can erase global budget contribution and in-flight request reconciliation identity; AI-only consent revoke is not serialized against an in-flight provider call; and the local request ID is not propagated to the provider. These require an approved bounded-context and lifecycle design before source implementation.
