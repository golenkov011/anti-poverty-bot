# G503 — AI capability-to-resource matrix and current runtime ownership

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `d110f4b56d94373b6944f21d4d53faa3d98391b9`
Scope: source-backed matrix mapping the proposed AI_DISPATCH / AI_EVIDENCE / AI_DELIVERY / lifecycle capabilities to current code owners, tables, transaction boundaries and missing adapters. Documentation-only. No source, tests, SQL/schema/migrations, database, provider, Telegram, Actions, merge or deployment changes.

Related contracts: G42, G201, G463, G464, G467, G496–G502.

## 1. Executive conclusion

The current runtime has one live AI reservation/consent capability inside USER_DATA, but the rest of the AI lifecycle is not owned by a unified purpose-bound transaction system.

- AI reservation and authorization checks are SQLite USER_DATA methods.
- Provider invocation has no durable ExternalOperation marker.
- Settlement and manual reconciliation are direct-storage functions that open their own transactions.
- Answer delivery is a consent read/check followed by a direct Telegram send.
- Revoke/close delete AI request, usage and reconciliation rows.
- Project-wide immutable accounting events and a project budget projection exist only as logical design in G42, not as the live runtime owner.
- Existing ExternalOperation persistence is payment-only or reminder-only; there is no AI capability or transaction purpose.
- The application USER_DATA manager explicitly refuses PostgreSQL. The generic PostgreSQL session can accept an injected builder, but the inspected application runtime does not provide/wire a concrete AI builder.

This matrix is the source inventory required before a final lock order or implementation boundary can be frozen. It does not choose that order.

## 2. Capability-to-resource matrix

| Proposed capability / phase | Current owner and callsite | Current resources touched | Transaction boundary | Missing contract |
|---|---|---|---|---|
| Authorization fence read | `SQLiteAuthorizationFenceCapability.lock_authorization_fence()`; called by `/ask` | `user_authorization_fences` by `user_id` | Caller-owned SQLite USER_DATA transaction; SQLite begins `BEGIN IMMEDIATE` | PostgreSQL live application builder; exact common lock order with AI budget and operation resources |
| Consent and entitlement check | `SQLiteUserDataAIConsentCapability._has_current_consents()`, `reserve_ai_request()`, `authorize_ai_dispatch()` | AI/privacy consent tables; `subscriptions` | Caller-owned USER_DATA transaction | Dedicated read-only dispatch authorization capability with explicit purpose |
| T1 user/global reservation | `SQLiteUserDataAIConsentCapability.reserve_ai_request()` | `ai_usage` aggregate by period; per-user `ai_usage(user_id,period)`; `ai_requests` | Caller-owned USER_DATA transaction; reservation and insert commit together | Separate user quota vs project budget owner; exact global bucket identity; stable request retry identity; O203-06 semantics |
| T2 invocation marker | No live method/callsite | No AI ExternalOperation or invocation marker created by `/ask` | No durable transaction exists | Atomic Fence + request + operation + budget handoff; committed RUNNING marker before network I/O |
| Provider call | `answer_financial_question()` from `commercial.py` | External provider only; no DB transaction intentionally held | Outside DB UoW | Typed provider result/evidence contract; safe correlation identity; UNKNOWN handling |
| T3 automatic settlement | `settle_ai_request_by_id()` → `_finish_ai_request()` | `ai_requests`; `ai_usage(user_id,period)` | Opens and commits its own direct-storage transaction | Caller-owned AI_EVIDENCE UoW; fence-aware exact operation check; append-only project event; typed evidence provenance |
| T3 denied-dispatch release | `fail_ai_request_by_id()` → `_finish_ai_request()` | `ai_requests`; `ai_usage` | Separate direct-storage transaction after dispatch check | Same UoW must prove no invocation marker committed; no generic failure-to-release mapping |
| Admin reconciliation prepare | `prepare_ai_request_reconciliation()`; `/ai_request_review` | `ai_requests`; `ai_request_reconciliation_confirmations` | Own direct-storage transaction | Purpose-bound AI_EVIDENCE prepare/read; evidence kind and source typed explicitly |
| Admin reconciliation claim | `claim_ai_request_reconciliation()`; `/confirm_ai_request` | `ai_request_reconciliation_confirmations` | Own direct-storage transaction | Claim linked to exact operation/evidence identity; stale confirmation handling under fence policy |
| Admin reconciliation apply | `reconcile_ai_request()`; `/confirm_ai_request` | `ai_requests`, `ai_request_reconciliation_confirmations`, `ai_usage` | Own direct-storage transaction; PostgreSQL row locks request → confirmation → usage | Fence-first evidence completion; provider evidence vs operator attestation; project event/projection; no release from ambiguous claim |
| T4 answer authorization | `authorize_ai_answer_delivery()` | `user_authorization_fences`, consent and `ai_requests` | Separate SQLite USER_DATA read/check transaction | Dedicated AI_DELIVERY intent/claim and delivery evidence |
| Telegram answer send | Direct `message.answer(answer)` | Telegram API | After authorization UoW commits | Durable delivery attempt identity, confirmed/UNKNOWN result, duplicate-send policy, answer payload retention decision |
| Revoke / close lifecycle | `SQLiteUserDataLifecycleCapability` | Fence transition; deletes `ai_consents`, `ai_usage`, `ai_requests`, associated reconciliation confirmation rows and other approved user tables | Caller-owned SQLite USER_DATA transaction | Exact unresolved-operation evidence handoff before deletion; D-05/O-113 purpose and retention |
| Project provider accounting | No runtime implementation found in inspected AI path | No live append-only AI project ledger/bucket capability | Not implemented | G42 immutable events, bucket projection, replay, provider/model/currency basis and idempotent usage identity |
| ExternalOperation for AI | No AI domain/capability | Existing `external_operations` schema; payment-only and reminder-only adapters | No AI transaction purpose/session capability | AI scope, identity, fingerprint, evidence verifier, repository and coordinator path |
| PostgreSQL AI runtime | No live app factory path | Legacy direct-storage AI SQL exists; generic session is injected-builder shell | `_user_data_transaction_manager()` refuses non-SQLite | Concrete PostgreSQL AI capability builder, adapter, session methods and independent-connection parity tests |

## 3. Exact current SQL/resource observations

### 3.1 USER_DATA reservation

Source: `sqlite_user_data_capabilities.py`, `SQLiteUserDataAIConsentCapability.reserve_ai_request()`.

Observed method sequence:
1. Require active transaction/user context.
2. Check current consent.
3. Read active `subscriptions` row.
4. Aggregate `SUM(request_count)` and `SUM(cost_kopecks)` from `ai_usage` for the period.
5. Read per-user `ai_usage` row.
6. UPSERT the user's `ai_usage` reservation.
7. INSERT `ai_requests(status='reserved')`.

The SQLite physical writer serialization is acquired earlier by `SQLiteTransactionSession.begin()` through `BEGIN IMMEDIATE`. This is not a PostgreSQL lock-order recipe. The current `SQLiteTransactionLockOrder` tracker has no AI request, global budget, project accounting or AI ExternalOperation resource fields.

### 3.2 Legacy settlement

Source: `commercial_storage.py`, `_finish_ai_request()`.

- PostgreSQL: locks the `ai_requests` row using `SELECT ... FOR UPDATE`.
- SQLite: begins `BEGIN IMMEDIATE`.
- Then updates `ai_usage` by subtracting the reservation and adding the passed amount.
- Then conditionally changes the request from `reserved` to `settled` or `failed`.
- It owns and commits its own connection/transaction.

This function cannot be called inside a new caller-owned AI_EVIDENCE UoW without violating the transaction ownership rule. It must be replaced at live callsites, not wrapped.

### 3.3 Legacy admin reconciliation

Source: `commercial_storage.py`, `prepare_ai_request_reconciliation()`, `claim_ai_request_reconciliation()`, `reconcile_ai_request()`.

PostgreSQL reconciliation currently locks:
- request row;
- confirmation row;
- usage row.

This sequence belongs to the legacy direct-storage path. It does not acquire the Authorization Fence and is not the final AI lock order. SQLite's `BEGIN IMMEDIATE` hides row-level interleavings that independent PostgreSQL connections must test explicitly.

### 3.4 Lifecycle deletion

Source: `sqlite_user_data_capabilities.py`, `SQLiteUserDataLifecycleCapability`.

Both revoke and close allowlists include:
- `ai_consents`;
- `ai_usage`;
- `ai_requests`.

Before deleting, the helper removes `ai_request_reconciliation_confirmations` belonging to the user's AI requests. Existing ExternalOperation rows are excluded from the user-data deletion allowlists, but the live AI path does not create an AI ExternalOperation to preserve the exact invocation state.

## 4. Transaction-purpose coverage

Current transaction purposes and session methods include USER_DATA, PAYMENT-related purposes, REFUND, REMINDER_DISPATCH, READINESS and other existing contexts. There are no explicit:
- `AI_DISPATCH`;
- `AI_EVIDENCE`;
- `AI_DELIVERY`.

The SQLite session has a concrete purpose-bound capability builder, but no AI capability set. The PostgreSQL session delegates to a builder, yet the inspected app factory `_user_data_transaction_manager()` explicitly refuses PostgreSQL. No PostgreSQL AI builder/adapter was found in the runtime tree.

A future AI purpose must not be added as a broad collection of unrelated methods to USER_DATA. G464's separation remains the safer capability boundary candidate.

## 5. Lock ownership and ordering questions still unresolved

The matrix exposes the resource families but does not choose their order. Before implementation, a single graph must reconcile:

1. Authorization Fence row and dispatch-blocked version.
2. Global provider budget serialization resource keyed by G42's complete logical dimensions `(period, provider_code, model_route, currency_basis)`.
3. Consent and entitlement reads.
4. User quota reservation/settlement rows under O203-06.
5. Exact AI request row and any reconciliation confirmation row.
6. AI ExternalOperation row and identity aliases.
7. Append-only project accounting event and project bucket projection.
8. Audit/outbox rows.
9. Lifecycle deletion and evidence-handoff resources.
10. Separate answer-delivery intent and its lease/receipt state.

The final graph must distinguish:
- physical lock acquisition order;
- logical authorization/capability order;
- mutation/insert order;
- transaction commit boundaries;
- external network I/O, which must occur only after the dispatch transaction commits.

G463 and G467 describe differing sequences in places. G201 requires the full cross-context resource graph and cycle check. Do not select one sequence by copying a paragraph from one prior design.

## 6. Implementation dependency order

1. Close owner/legal gates: O203-06, D-05/O-113/D-10, D-08, currency/FX, provider evidence and delivery payload policy.
2. Approve AI operation domain/scope, stable pre-call identity and safe fingerprint.
3. Freeze the complete lock graph and exact transaction-purpose boundaries.
4. Define typed domain contracts and pure state transitions.
5. Add RED unit tests for evidence classes, tariff matching and state transitions.
6. Implement SQLite AI_DISPATCH and AI_EVIDENCE adapters in isolated purpose-bound UoWs.
7. Add project-owned accounting events/projection and lifecycle evidence handoff under the approved retention contract.
8. Migrate /ask settlement and admin reconciliation; preserve legacy unresolved requests without fabricated invocation state.
9. Add AI_DELIVERY separately; do not make delivery a side effect of provider settlement.
10. Implement PostgreSQL adapter and independent-connection concurrency/fault-injection tests.
11. Remove legacy functions only after every live callsite and compatibility dependency is migrated and tests prove parity.

## 7. Explicit non-actions

- No final global lock order was selected.
- No AI ExternalOperation domain or capability was implemented.
- No schema, DDL, migration or backfill was created.
- No legacy request rows were migrated or deleted.
- No USER_DATA lifecycle allowlist was changed.
- No provider pricing or runtime accounting behavior was changed.
- No PostgreSQL backend was enabled.
- No source, tests, database, provider, Telegram, Actions, merge or deployment changes were made.

## 8. Verification status

This is a source-backed design matrix. Source methods and their SQL/resource references were inspected. Tests were not run. The matrix is not runtime verification and does not claim that any new AI capability exists.
