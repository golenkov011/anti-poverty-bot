# G464 — AI UoW capability and transaction-purpose matrix

Date: 2026-12-29  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Parent: `c4a568f672b6be1859e4a043f9be60c085e9f81c`  
Status: documentation-only candidate API contract; no source/schema/test authorization.  
Related: G203–G207, G214, G459–G463.  
Scope: define the minimum purpose-bound capabilities for AI reserve/start, evidence-only completion/reconciliation, answer delivery and lifecycle handoff. No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Executive result

The current `USER_DATA` UoW is too broad for the future paid AI lifecycle in one important way and too narrow in another:

- It exposes AI consent plus legacy AI request reservation/dispatch/delivery methods.
- It does not compose canonical ExternalOperation, project-owned budget events/projection, trusted provider evidence or durable answer delivery.
- It has no separate capability boundary for completing an already-started AI operation after consent revoke/account close.
- `TransactionPurpose` has no AI-specific purpose; `TransactionBackendSession` has no AI capability builders.

Do not add all AI methods to the current USER_DATA capability set. Keep consent management and user-data lifecycle there, but separate AI dispatch, AI evidence/accounting and answer delivery into purpose-bound capability sets.

The smallest safe target is three AI UoW purposes:
1. `AI_DISPATCH` for T1 reserve and T2 invocation marker;
2. `AI_EVIDENCE` for T3 settlement, UNKNOWN reconciliation and narrow lifecycle evidence handoff;
3. `AI_DELIVERY` for T4 answer-delivery authorization and receipt.

Existing `USER_DATA` remains the owner of privacy/AI consent mutation and approved user-data lifecycle operations. It must not directly delete unresolved provider accounting evidence.

This is a candidate interface design, not approval to add enum members or edit code.

## 2. Design principles

- One connection and one transaction per UoW; no nested `get_db()` helper.
- One per-user Authorization Fence is the first lock/CAS point.
- Capabilities expose narrow domain methods, never a raw connection or arbitrary SQL.
- Purpose determines which capabilities exist; methods also validate exact operation state, user scope, fence version and idempotency.
- T1/T2 can authorize new provider work; T3 cannot.
- T3 may finish only an exact request whose durable invocation marker already committed. A blocked fence does not authorize dispatch, but does not erase the accounting duty for an already-started call.
- T4 delivery is independent from provider settlement and cannot call the provider.
- Provider and Telegram I/O remain outside database transactions.
- Payment UoW and ExternalOperation payment semantics remain unchanged.
- User quota, project provider accounting, provider operation lifecycle and answer delivery remain separate state dimensions.
- Do not widen a capability simply because one handler currently calls several legacy helpers.

## 3. Proposed purpose matrix

| Purpose | T1 reserve | T2 invocation marker | T3 settle/reconcile | T4 answer delivery | Consent mutation | User-data deletion |
|---|---:|---:|---:|---:|---:|---:|
| `AI_DISPATCH` | Yes | Yes | No | No | No | No |
| `AI_EVIDENCE` | No | No | Yes | No | No | No |
| `AI_DELIVERY` | No | No | No | Yes | No | No |
| `USER_DATA` | No | No | No | No | Existing consent operations only | Approved user-owned data only |

No purpose combines all four phases. A call to an unsupported method must be impossible because the capability is absent, not merely rejected by a handler convention.

## 4. Capability sets

### 4.1 `AI_DISPATCH` — reserve and mark invocation

Required capability set:

- **AuthorizationFenceCapability** — lock exact user fence first; capture and validate authorization version.
- **AIRequestDispatchCapability** — create/resolve one stable request identity, reserve once, read exact request, mark invocation-started with expected state/version.
- **AIConsentEntitlementReadCapability** — verify current privacy consent, AI consent, lifecycle state and active entitlement inside the same transaction. Read-only; no grant/revoke methods.
- **UserQuotaReservationCapability** — reserve/consume according to the final O203-06 policy; no project-global spend aggregation from user-owned rows.
- **ProjectBudgetReservationCapability** — acquire the one global provider/model/period serialization resource, check budget and reserve global exposure atomically.
- **AIExternalOperationCapability** — prepare/get and claim/start the canonical AI ExternalOperation, persist lease/fencing version and append operation audit.
- **ProjectAccountingReservationCapability** — append the unique reservation event and update the project-owned bucket projection in the same transaction.

Allowed operations:
- T1 reserve exact request + operation + user quota reservation + global budget reservation atomically.
- T2 revalidate fence and exact request; persist RUNNING/invocation marker and operation audit before provider I/O.

Forbidden:
- provider network calls inside the UoW;
- settle/release/confirm-no-charge;
- manually mark UNKNOWN as no-charge;
- change privacy/AI consent;
- deliver Telegram answer;
- delete user data;
- mutate payment or subscription state.

T1 and T2 may share the same purpose because both are pre-provider authorization/dispatch preparation. They still require separate short transactions and exact state transitions.

### 4.2 `AI_EVIDENCE` — settlement and evidence-only completion

Required capability set:

- **AuthorizationFenceEvidenceCapability** — lock/read the exact existing user's fence first, including when dispatch is blocked. It must not expose an unblock/restore method.
- **AIRequestEvidenceCapability** — resolve/lock only an existing request with a durable invocation marker; expose minimal status and opaque request identity, not prompt/answer/profile.
- **AIExternalOperationEvidenceCapability** — resolve and transition only the exact existing canonical operation; no prepare, no new claim for provider dispatch and no new operation identity.
- **ProviderEvidenceVerificationCapability** — accept only typed evidence created by a trusted verifier boundary; distinguish provider-confirmed usage, authoritative no-charge and ambiguous/unknown.
- **ProjectAccountingSettlementCapability** — append one immutable usage/no-charge/unknown event and update the global bucket projection exactly once.
- **UserQuotaSettlementCapability** — update the user quota projection only under approved O203-06 semantics and approved retention scope.
- **AIReconciliationCapability** — optional exact operator-review workflow for an existing request; operator attestation must remain distinguishable from provider-verified evidence.

Allowed operations:
- T3 settle a confirmed provider result;
- release monetary reserve only with authoritative no-charge/not-started proof;
- move reserved exposure to UNKNOWN without reducing total budget consumption;
- reconcile an existing UNKNOWN/NEEDS_REVIEW operation from trusted evidence;
- list minimal opaque unresolved references and perform a durable evidence handoff required by G34 close.

Forbidden:
- create a new request or provider operation;
- reserve user quota or global budget;
- authorize/perform provider dispatch;
- set/revoke consent or restore the fence;
- grant subscription entitlement;
- read financial profile, diagnostic answers, prompts or answers;
- create or send a Telegram answer;
- delete unresolved evidence;
- infer zero cost from missing rows, timeout, lease expiry or missing provider history.

The blocked-fence path is an explicit exception only for accounting completion of an exact pre-authorized operation. It is not a general post-close data access capability.

### 4.3 `AI_DELIVERY` — answer delivery

Required capability set:

- **AuthorizationFenceCapability** — first lock and exact authorization version.
- **AIDeliveryAuthorizationCapability** — verify current privacy/AI consent, lifecycle and the exact settled request under the current policy.
- **AIDeliveryIntentCapability** — create/claim one delivery occurrence with lease/fencing version and persist confirmed/UNKNOWN result.
- **MinimalAnswerPayloadCapability** — only if the separate payload/retention/legal decision approves persistence. Otherwise the capability must not exist and the product must accept the weaker delivery guarantee.

Allowed operations:
- authorize one delivery attempt for an exact settled request;
- suppress delivery when current consent/fence does not permit it;
- persist confirmed or UNKNOWN Telegram delivery evidence.

Forbidden:
- provider calls or AI accounting changes;
- new AI request or quota reservation;
- consent mutation;
- payment/subscription mutation;
- reading unrelated financial profile or history;
- automatic resend after ambiguous send without a separately approved duplicate-safe policy.

The Telegram send occurs only after commit. A delivery retry must reuse the same already-generated answer/payload reference and must never call the AI provider again.

### 4.4 Existing `USER_DATA` purpose

Keep:
- Authorization Fence;
- privacy consent management;
- AI consent grant/revoke;
- lifecycle close/revoke and approved product-data deletion;
- diagnostic progress/finalization, paid follow-up, reminder settings, expense breakdown and financial history.

Remove from the target USER_DATA surface after a separately approved migration:
- AI request reservation;
- provider invocation authorization;
- answer delivery authorization;
- any direct mutation of project-global accounting.

The current `UserDataAIConsentCapability` combines consent mutation, reservation, dispatch and delivery. It is a legacy composition boundary and must be split incrementally; do not silently change its runtime behavior in this documentation package.

Lifecycle deletion must not directly erase unresolved AI request/operation/accounting evidence. G34 orchestration must first invoke the narrowly scoped evidence handoff/reconciliation contract and then delete only the categories approved by D-05/O-113.

## 5. Backend session and manager contract

The future backend session needs one typed builder per purpose, for example:

- `ai_dispatch_capabilities()`;
- `ai_evidence_capabilities()`;
- `ai_delivery_capabilities()`.

The transaction manager must:
1. validate purpose and write/read mode before opening a session;
2. create exactly one private backend session;
3. begin one transaction;
4. request exactly the capability set for the purpose;
5. reject a backend that returns the wrong capability-set type or missing required protocol;
6. commit once on clean exit;
7. rollback at most once after successful begin;
8. close in all cases;
9. never retry an uncertain commit.

No raw backend connection is returned to the service. No capability builder may silently return a superset for convenience.

### Backend parity

SQLite:
- use the existing explicit session lifecycle and BEGIN IMMEDIATE writer serialization;
- compose only the capabilities for the requested purpose;
- preserve fail-closed fence semantics;
- add exact state/rowcount checks and deterministic local lock-order assertions.

PostgreSQL:
- requires a concrete capability builder and real adapters for every exposed protocol;
- must lock the user fence before period advisory/bucket serialization and all domain rows;
- must prove request → confirmation → ExternalOperation → quota/accounting order;
- must use independent-connection concurrency and rollback tests;
- must fail closed until the complete AI capability set exists.

Fake builders or Protocol conformance alone are not PostgreSQL adapter evidence.

## 6. Capability methods: minimum contract surface

Names below are conceptual; do not treat them as approved Python identifiers.

| Capability | Minimum methods | Critical guard |
|---|---|---|
| Authorization Fence | `lock(user_id)`, `snapshot(user_id)` | Fence first; missing row blocks. |
| AI consent/entitlement read | `authorize_dispatch(user_id, expected_version, policy_refs)` | Current consent, lifecycle and entitlement inside same transaction. |
| AI request dispatch | `reserve_or_get(identity)`, `mark_invocation_started(request_id, expected_state, fence_version)` | Stable request identity; exact CAS. |
| AI request evidence | `get_started_for_evidence(request_id)`, `lock_exact(request_id)` | Must prove invocation marker already committed. |
| AI ExternalOperation | `prepare_or_get`, `claim_and_start`, `finish_with_evidence`, `mark_unknown` | Evidence purpose cannot prepare/dispatch. |
| Global budget | `lock_period`, `reserve`, `settle`, `release_with_proof`, `retain_unknown` | One canonical period resource; idempotent event identity. |
| User quota | `reserve`, `settle`, `release` | Only after O203-06 policy is specified. |
| Provider evidence | `verify_usage`, `verify_no_charge` | Typed trusted evidence; no raw provider payload in journal. |
| AI delivery | `authorize`, `claim`, `confirm`, `mark_unknown`, `suppress` | No provider/accounting methods. |
| Lifecycle evidence handoff | `list_unresolved_refs`, `handoff_exact` | Opaque minimum evidence; no content or bulk unrestricted export. |

Do not create a general-purpose AI repository with unrestricted CRUD. Each capability should expose only the operations needed by its UoW purpose.

## 7. Data visibility and retention boundary

The AI UoW must not return or persist by default:
- raw user question or generated answer;
- financial profile or diagnostic answers;
- Telegram user ID in project-global accounting;
- raw provider request ID or provider payload;
- HMAC key material;
- payment identifiers or subscription charge IDs;
- unrelated user product records.

Project-global accounting should use opaque operation/event identities with no stable user identifier unless an explicit legal/owner decision authorizes the linkage. The AI operation's user linkage belongs in the user-scoped operation context and must be minimized/retained under D-05/O-113.

A durable answer payload is a separate capability only after legal/data-purpose review. Cost evidence does not justify retaining answer text.

## 8. Migration sequence

1. Freeze this capability matrix and reconcile it with G463's exact local lock order.
2. Define the AI ExternalOperation domain/envelope/fingerprint and additive schema version.
3. Define pure state transitions and typed provider evidence outcomes.
4. Add capability protocols and purpose validation without wiring handlers.
5. Implement SQLite adapters and focused tests.
6. Implement PostgreSQL adapters and independent-connection parity tests.
7. Migrate /ask reserve/start/settlement to the AI UoWs.
8. Migrate revoke/delete to evidence handoff before any permitted cleanup.
9. Add separate answer delivery intent and Telegram result handling.
10. Remove legacy combined methods only after full caller inventory, tests and explicit approval.

Each step is independently reviewed; no big-bang rewrite.

## 9. Open gates

- O203-06 quota semantics remain unresolved.
- D-05/O-113 legal purpose, minimal retained linkage and retention duration remain unresolved.
- Provider usage/no-charge evidence and pricing version semantics remain unresolved.
- AI payload and consent notice alignment remains unresolved.
- Answer payload retention and duplicate-send policy remain unresolved.
- Physical schema/migration and user-fence placement remain unapproved.
- PostgreSQL AI adapters and concurrency proof do not exist.
- Existing legacy USER_DATA methods and direct storage callers still need a full callsite migration inventory.

## 10. Non-actions

No application source, tests, SQL, schema or migrations changed. No tests, compile, lint or Actions were run. No database/Neon, provider or Telegram API was accessed. No production, service, PR, merge or deployment action was performed.

**Conclusion:** G464 defines three minimal AI UoW purposes and isolates post-revoke accounting from dispatch and delivery. It avoids expanding USER_DATA into a universal capability bundle and preserves the existing Payment UoW boundary. It remains a candidate contract pending source review and the open policy/schema/provider gates.
