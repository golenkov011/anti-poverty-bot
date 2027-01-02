# G520 — proposed SQLite AI_DISPATCH schema and lifecycle mapping

- Date: 2027-01-02
- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Parent: G519; reconciles G463, G464, G501, G504, G508 and G509.
- Status: design proposal only. No DDL, migration, source wiring, database change or production authorization.
- Purpose: prepare the smallest coherent physical-schema boundary needed before P1 T1/T2 can be implemented safely.

## 1. Why the current tables cannot safely carry P1

Current live T1 writes:
- one random `ai_requests.request_id` per call;
- a per-user `ai_usage(user_id, period)` projection;
- an estimated reserve in that user-owned projection.

Current T2 only reads the request's `reserved` status and returns a boolean. It does not write an invocation marker.

Current privacy-revoke/account-close allowlists delete `ai_requests` and `ai_usage`. The current global cap is calculated by summing those user-owned rows. Consequently:
- retries have no stable logical request identity;
- a marker placed only on `ai_requests` would be deleted by lifecycle cleanup;
- deleting a user's row can change the historical project-wide budget total;
- the project has no append-only event from which to rebuild or audit its global exposure.

A status-only patch is therefore not a safe P1 implementation.

## 2. Required logical records

The following is a logical mapping proposal, not approved table names or SQL.

### 2.1 AI request identity

Minimum facts:
- opaque internal request identity;
- stable logical idempotency identity for one inbound user action;
- owning user reference, held separately from project-wide accounting;
- period/policy version references fixed at T1;
- request lifecycle status;
- immutable link to exactly one canonical ExternalOperation identity.

Rules:
- a retry of the same inbound action resolves the same request and cannot reserve again;
- a genuinely new user action gets a new identity, even if its question text is identical;
- do not derive identity from or persist the prompt, answer or financial profile;
- the idempotency key's origin, hashing/HMAC, key version and retention remain explicit design inputs; do not silently use raw Telegram update payloads.

### 2.2 Canonical AI ExternalOperation

The existing ExternalOperation framework remains the owner of the provider-effect lifecycle.

Required additive work:
- explicitly approved AI domain/operation type;
- exact fingerprint schema and immutable identity alias rules;
- exact request-to-operation relation;
- T2 transition to RUNNING with lease/fencing evidence and a durable audit event;
- exact UNKNOWN/NEEDS_REVIEW handling after ambiguous provider outcomes.

T2's committed RUNNING transition is the invocation linearization marker. It must commit before provider I/O. It must be impossible to claim or invoke the same logical operation twice.

The AI domain must not be added by widening a generic PRODUCT/PAYMENT path or by bypassing ExternalOperation identity/audit invariants.

### 2.3 User quota reservation

User quota is separate from project spend.

A dedicated user-scoped reservation/projection is needed if the final O203-06 policy cannot be represented safely by the current `ai_usage.request_count` aggregate. It must:
- use a test-injected policy during tests;
- bind reservation to the exact request identity;
- be consumed at the committed invocation marker according to the approved policy;
- be released only with trusted proof that invocation did not start;
- remain UNKNOWN/held after ambiguous outcome.

Exact free/helper/premium counts and cycle rules remain owner inputs. No production values are introduced here.

### 2.4 Project-owned budget event ledger

A project-wide event ledger must be independent of user-owned rows.

Minimum event classes:
- reservation;
- confirmed usage/settlement;
- confirmed no-charge release;
- UNKNOWN exposure;
- verified reconciliation adjustment.

Every event needs:
- immutable event identity;
- canonical operation identity;
- complete budget key;
- evidence class/provenance;
- integer amount in the event's declared currency basis;
- period and timestamp;
- verifier/calculation/policy version references where applicable.

The event must not contain:
- user ID or stable user profile reference;
- prompt, answer, diagnostic data or financial profile;
- API key, authorization header or raw provider payload;
- raw provider request/response identifier.

A safe evidence digest/reference is optional only after its purpose, key version, access and retention are approved.

### 2.5 Project budget bucket

The rebuildable/transactional projection key must preserve all G42 dimensions:

`(period, provider_code, model_route, currency_basis)`

It must keep distinct:
- settled confirmed spend;
- open reservations;
- UNKNOWN exposure.

The bucket is updated in the same transaction as the unique accounting event. It uses exact version/CAS semantics. A local estimate, local tariff calculation or operator attestation must not be silently promoted to provider-confirmed billing.

A bucket with a different currency basis must never be netted against another bucket. No FX conversion is implied.

## 3. T1 and T2 transaction shape

### T1 — stable reserve

One short write transaction:
1. lock the exact user's Authorization Fence first;
2. validate fence generation, current privacy consent, AI consent, lifecycle and entitlement;
3. acquire exactly one canonical project-budget serialization resource;
4. resolve/create the stable logical request identity;
5. enforce user quota with an exact request-bound reservation;
6. prepare/get the exact AI ExternalOperation and its complete approved aliases;
7. append one unique project reservation event;
8. update the project budget bucket atomically;
9. commit once.

A duplicate retry returns the existing request/reservation or a deterministic conflict. It never creates a second request or event.

### T2 — invocation marker

A separate short write transaction:
1. lock the same user's Authorization Fence first;
2. revalidate current fence generation, privacy consent, AI consent, lifecycle and entitlement;
3. lock the exact request;
4. lock its exact ExternalOperation;
5. require the expected pre-invocation state, lease/fencing version and immutable correlation;
6. transition the operation to RUNNING and append its audit event;
7. commit once.

Only after commit may the handler invoke the provider.

No provider call, network I/O, sleep or external retry may occur while the transaction is open.

The T2 marker is the linearization point:
- if revoke/close wins before T2 commits, T2 fails and the provider is not called;
- if T2 commits first, later revoke/close blocks new work but must preserve the exact started operation for evidence-only T3.

This ordering is deterministic because SQLite write UoWs use `BEGIN IMMEDIATE`. Tests must use independent connections and explicit barriers. This SQLite proof does not establish PostgreSQL row-lock parity.

## 4. Lifecycle and retention handoff

The current lifecycle table allowlists cannot remain unchanged after P1 is wired.

Required future behavior:
- pre-marker reservations may be released only with durable proof that T2 never committed;
- post-marker operations must be handed off to a narrow AI_EVIDENCE path before deletion;
- project accounting events/buckets must never be deleted as a side effect of user profile deletion;
- only exact minimum operation evidence and user linkage required for T3 may survive;
- prompts, answers, diagnostic answers and financial profile data are not part of this evidence handoff;
- missing/legacy `reserved` rows without a committed marker are not silently upgraded to RUNNING.

The exact user-linkage field, unlinking behavior, legal basis, retention duration, access roles, backup behavior and deletion trigger remain unresolved under D-05/O-113. No retention period is assumed by this proposal.

## 5. Lock order

This proposal retains the G463 order and does not introduce a new competing order:

1. user Authorization Fence;
2. one canonical project budget period serialization resource;
3. AI request rows;
4. reconciliation confirmation rows, if any;
5. canonical ExternalOperation rows;
6. ExternalOperation identity aliases;
7. user quota projection rows;
8. append-only project accounting event;
9. project budget bucket projection;
10. ExternalOperation audit/outbox rows.

Every future AI writer, revoke/close handoff, reconciliation and settlement path must be checked against the complete wait-for graph before claiming the order is proven.

## 6. Test-only policy fixture

Tests must inject policy values and identities. They must not inherit production environment variables or invent defaults.

The fixture needs symbolic, test-only values for:
- user quota and its cycle;
- project budget cap and period;
- provider/model/route/currency-basis tuple;
- reservation estimate;
- approved tariff and calculation version;
- idempotency identity and expected operation identity.

Assertions are relational: one reservation under duplicate concurrency, no over-admission, exact-once event application, no release on UNKNOWN, and actual verified cost preserved even when it exceeds reserve.

## 7. P1 implementation blockers to close

Before adding DDL or wiring the SQLite adapter, explicitly resolve:
1. owner-approved stable idempotency identity source and hashing/retention;
2. AI ExternalOperation domain, operation type, fingerprint schema and alias set;
3. physical schema for request-operation link, user quota reservation, project event ledger and budget bucket;
4. legal purpose and retention/unlink rules for the minimum user-operation linkage;
5. approved budget currency/cap/period and exact provider/route/tariff evidence policy;
6. exact user quota numbers/cycle and treatment of revoke, expiry, refund and UNKNOWN.

Engineering must additionally prove:
- all global budget writers use the same serialization resource;
- T1 writes request, operation, quota and project event/bucket atomically;
- T2 marker commits before provider call;
- revoke-before-marker prevents the call;
- marker-before-revoke preserves exact evidence;
- rollback after every injected write leaves no partial reservation;
- no provider I/O occurs inside the transaction.

## 8. Non-actions

This document is a proposal only. It adds no SQL or migrations and makes no live runtime changes. No tests, database, Neon, provider, Telegram, production configuration, merge or deployment action was performed.

**Conclusion:** P1 is implementable, but only as a coherent T1/T2 + lifecycle evidence foundation. A partial marker on the current deletable `ai_requests` row would violate the already-approved evidence-preservation requirement and is rejected.
