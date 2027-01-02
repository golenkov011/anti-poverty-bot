# G502 — AI ExternalOperation integration feasibility and adapter boundary audit

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `890885b7eb10d395516fcfdb17dc001a339f9637`
Scope: source-backed audit of the existing ExternalOperation domain model, coordinator, SQLite adapters, transaction-session capability sets and evidence type against the proposed AI_DISPATCH/AI_EVIDENCE lifecycle. Documentation-only. No source, tests, SQL/schema/migrations, database, provider, Telegram, Actions, merge or deployment changes.

Related contracts: G42, G201, G464, G467, G496–G501.

## 1. Executive conclusion

The existing ExternalOperation implementation provides useful state-machine primitives (PREPARED, CLAIMED, RUNNING, SUCCEEDED, UNKNOWN, NEEDS_REVIEW), lease/fencing, compare-and-swap transitions and verifier-issued effect/no-effect evidence. It is not currently an AI operation adapter.

The source has three domains: PRODUCT, PAYMENT and OPERATIONAL. Runtime capability implementations are deliberately scoped:
- PRODUCT uses a generation-scoped operation UoW and immutable UserDataContext.
- PAYMENT uses a caller-owned composed UoW with PaymentTransactionCapability locking first; its SQLite repository rejects non-PAYMENT operations.
- Telegram reminders use a dedicated user-scoped OPERATIONAL capability tied to a locked reminder occurrence and explicitly reject other operation shapes.
- Other user-scoped OPERATIONAL operations require the full generation-scoped UoW and UserDataContext.

There is no AI domain, no AI ExternalOperation capability set, no AI transaction purpose/session builder, and no PostgreSQL AI operation adapter in the inspected runtime tree. Reusing PAYMENT or reminder persistence for AI would violate existing ownership boundaries. Reusing generic user-scoped OPERATIONAL without changing its generation/fence contract would also be incorrect for the current AI request, which is user-scoped but not product-generation-scoped.

**Important:** adding `AI` to the enum alone would not create a working AI capability. The envelope rules, canonical identity, safe fingerprint, SQLite repository, transaction-purpose builder, coordinator lock scope, schema constraints/indexes, audit semantics, verifier evidence and PostgreSQL parity would all need an explicit compatible contract.

## 2. Source-backed current boundaries

### 2.1 Domain and envelope

Source: `external_operation.py`.

Current domains:
- `PRODUCT`
- `PAYMENT`
- `OPERATIONAL`

Current envelope rules:
- PRODUCT requires `user_id` and `generation_id`.
- PAYMENT requires `user_id`, forbids `generation_id`, and requires a versioned external-reference digest.
- The reminder exception is OPERATIONAL, requires `user_id`, forbids `generation_id`, and forbids external-reference digest metadata.
- Any other user-scoped OPERATIONAL operation must supply `user_id` and `generation_id` together.

The live AI request has a user identity but no immutable product generation. It therefore cannot use the ordinary user-scoped OPERATIONAL envelope as-is. The reminder exception is specific to `telegram_reminder_send` and cannot be reused as a generic AI escape hatch.

### 2.2 Identity

Source: `ExternalOperationIdentity` and `ExternalOperationEnvelope.canonical_identity` in `external_operation.py`.

The current canonical identity requires:
- domain;
- user_id;
- provider;
- operation_type;
- external_reference_hash;
- digest algorithm version;
- digest key version.

The identity is explicitly a versioned HMAC alias for a logical external operation. For AI, the provider may not issue a request ID until after dispatch, and provider idempotency is not assumed. Therefore an AI operation needs an approved stable pre-call identity and a separately defined later provider correlation/evidence reference. The existing external-reference field must not silently change meaning from a provider external reference to an arbitrary internal UUID hash without a contract and schema review.

The payment fingerprint builder is payment-specific and has an allowlist of payment fields. It is not an AI fingerprint schema and must not be reused to fingerprint prompts, answers, profile summaries or arbitrary provider payloads.

### 2.3 Evidence type

Source: `VerifiedExternalOperationEvidence` in `external_operation.py`.

Current verifier-issued evidence carries:
- operation ID;
- provider;
- external-reference hash;
- EFFECT_CONFIRMED or NO_EFFECT_CONFIRMED;
- evidence/query-scope hashes;
- pages fetched;
- observation time and query-complete marker.

It does not carry:
- input/output token usage;
- exact requested/reported model and route;
- tariff/pricing version;
- currency and amount;
- whether amount is estimate, locally calculated, provider-reported or billing-confirmed;
- operator attestation as a distinct evidence class.

The generic effect/no-effect proof can help resolve whether an external operation had an effect, but it cannot alone prove AI billing amount or cost provenance. G500/G501 require a typed AI provider-usage/billing evidence contract.

### 2.4 SQLite adapter ownership

Source: `sqlite_payment_capabilities.py`, `sqlite_reminder_capabilities.py`, `sqlite_transaction_session.py`.

- `SQLiteExternalOperationRepository` is explicitly documented as payment-only.
- Its read, identity, alias insertion and operation insertion paths reject non-PAYMENT records/identities.
- It requires the caller to have acquired `PaymentTransactionCapability.lock_payment_scope(user_id)`.
- `SQLiteReminderExternalOperationCapability` is reminder-only; it validates a locked reminder occurrence, checks ownership/linkage and accepts only the reminder operation type/domain.
- The SQLite capability builder exposes USER_DATA, PAYMENT, REFUND, REMINDER_DISPATCH, READINESS and other existing purposes, but no AI_DISPATCH, AI_EVIDENCE or AI_DELIVERY purpose.
- The USER_DATA builder currently exposes the legacy AI consent/reservation/check capability, not ExternalOperation persistence.

This is deliberate purpose separation, not a missing import that can be patched by wiring one class into the existing builder.

### 2.5 Coordinator lock scope

Source: `external_operation_coordinator.py`, `_lock_scope()`.

Current behavior:
- PRODUCT calls `lock_product_context()`.
- PAYMENT requires the caller to have acquired the payment lock in the same composed UoW; ExternalOperation deliberately has no payment-lock authority.
- Reminder uses a dedicated ReminderExternalOperationCapability and verifies the reminder fence/occurrence lock.
- Other user-scoped OPERATIONAL work requires the full generation-scoped operation UoW and exact UserDataContext.
- Global OPERATIONAL work must not receive product context.

AI dispatch/evidence needs a purpose-specific composition across the Authorization Fence, AI request identity/state, project budget serialization, user quota (subject to O203-06), ExternalOperation and project accounting. None of the current branches represents that ownership contract.

## 3. Why direct reuse is unsafe

| Reuse idea | Why it does not fit |
|---|---|
| Use PAYMENT domain/repository | Payment lock ownership, payment-only identity/fingerprint allowlists and repository guards reject or misclassify AI operations. |
| Use reminder OPERATIONAL exception | It is bound to reminder occurrence identity, reminder fence and reminder-specific lifecycle; AI is not a reminder. |
| Use generic user-scoped OPERATIONAL | It requires product generation context, which the current AI request does not have. |
| Add AI to ExternalOperationDomain only | Envelope, canonical identity, coordinator lock scope, adapter, session builder, SQL constraints, tests and PostgreSQL parity remain unsupported. |
| Reuse VerifiedExternalOperationEvidence unchanged | Effect/no-effect history does not prove token usage, pricing, currency or provider billed amount. |
| Reuse PaymentFingerprintSchema | It is explicitly payment-field allowlisted and must not receive AI prompt/profile/answer content. |

## 4. Integration contract that must be designed

Before implementation, a dedicated AI operation boundary must specify:

1. **Domain/scope:** whether AI receives a distinct ExternalOperation domain or a separately typed operation journal. It must be user-scoped without requiring product generation, while project accounting remains user-ID-free.
2. **Pre-call identity:** one stable opaque operation/request identity created before provider I/O; no assumption of provider idempotency or pre-existing provider request ID.
3. **Provider correlation:** optional later provider request/usage event reference, with a separate approved safe/HMAC representation and retention policy.
4. **Fingerprint:** exact allowlisted non-content fields (provider, route, model, pricing version, request contract version, reservation policy version); never prompt, answer, profile, API key or raw payload.
5. **Lock ownership:** Fence-first domain authorization and one globally consistent AI budget serialization resource, reconciled against G42/G463/G467 and the full G201 resource graph. Do not copy the payment or reminder lock sequence.
6. **Dispatch marker:** a committed RUNNING/invocation marker before network I/O; after that point a timeout/worker crash is UNKNOWN, not not-started.
7. **Evidence:** typed provider response usage, local tariff calculation, authoritative billing/no-charge evidence and operator attestation remain distinct.
8. **Accounting:** append-only project accounting event and replayable bucket projection are updated atomically/idempotently with operation evidence; user quota remains separate under O203-06.
9. **Lifecycle:** blocked-fence evidence-only completion for the exact started operation; no new dispatch or delivery after revoke/close; minimal evidence handoff governed by D-05/O-113.
10. **Delivery:** separate AI_DELIVERY purpose, not a terminal status hidden inside the provider operation.
11. **Backend parity:** SQLite and PostgreSQL adapters implement the same contract; PostgreSQL requires independent-connection lock/concurrency tests.
12. **Schema compatibility:** explicit SQLite/PostgreSQL domain constraints, partial indexes, identity alias constraints, audit invariants, migration and rollback plan.

## 5. Candidate architectural options (not selected)

### Option A — dedicated AI domain in ExternalOperation

Advantages:
- AI operation identity and audit are explicit rather than overloaded into OPERATIONAL.
- Repository queries and domain policies can distinguish AI from payments, reminders and product operations.
- AI can receive its own purpose-bound capability and lifecycle evidence handoff.

Costs/risks:
- Requires additive domain support across envelope, coordinator, SQLite/PostgreSQL schema constraints, indexes, adapters, migrations, tests and operational queries.
- Does not by itself solve project accounting, provider evidence or lock order.

### Option B — retain OPERATIONAL with a dedicated AI operation type and capability

Advantages:
- Avoids adding a new top-level domain if the existing domain taxonomy intentionally groups all non-payment/non-product operations.

Costs/risks:
- Requires a carefully bounded AI exception to current generation-scoped OPERATIONAL rules.
- Generic operational queries/audits may mix AI and unrelated operational actions unless all readers are domain/purpose-filtered.
- Risk of expanding OPERATIONAL into a catch-all domain.

### Option C — separate AI operation journal, linked to ExternalOperation only if appropriate

Advantages:
- Can give AI billing evidence a purpose-built data model without forcing payment/product envelope semantics onto it.

Costs/risks:
- Creates another operation state machine unless ownership boundaries are exceptionally clear.
- Risks duplicating lease/fencing/UNKNOWN logic already owned by ExternalOperation.
- G42/G464 explicitly caution against independent duplicate state machines.

No option is approved by this audit. The owner should select only after the complete capability/resource graph and schema impact are reviewed. Do not create a parallel state machine by default.

## 6. Required proof before a code change

- Contract tests for AI domain/scope and rejection of invalid generation/payment/reminder combinations.
- Identity tests for same logical request retry, alias rotation, conflict and provider ID arriving only after dispatch.
- Fingerprint tests proving no prompt, answer, financial profile, credentials or raw provider payload are accepted.
- Coordinator tests proving Fence/budget/request/operation lock ownership and no provider I/O before committed RUNNING.
- Lifecycle tests proving revoke/close wins before marker => no provider call; marker wins first => exact evidence survives and can settle without reopening dispatch.
- Evidence tests separating effect, usage, local tariff calculation, billing-confirmed amount, no-charge proof and operator attestation.
- SQLite repository tests with real transactions and rollback.
- PostgreSQL tests with independent connections and deterministic barriers after the concrete adapter exists.
- Schema/migration tests for every supported backend and fail-closed behavior while adapter/schema is incomplete.

## 7. Current implementation boundary

No source changes are authorized by this audit. In particular:
- do not change `ExternalOperationDomain` yet;
- do not route AI through PAYMENT or reminder repositories;
- do not add AI methods to the broad USER_DATA capability set;
- do not change `/ask` or admin reconciliation callsites;
- do not create DDL or migrations;
- do not enable PostgreSQL AI runtime;
- do not alter production configuration.

The next safe artifact is a cross-file capability/resource matrix that maps each proposed AI capability method to its transaction purpose, exact lock owner, table/row/index, SQL adapter and lifecycle policy. That matrix must reconcile G201, G42, G463, G464, G467 and G497 before any final lock order is selected.

## 8. Verification and non-actions

This is a source-inspection and design-feasibility artifact. It is not a test result or an implementation claim.

No tests were run. No source, tests, SQL/schema/migrations, DB, provider, Telegram, Actions, merge or deployment changes were made.
