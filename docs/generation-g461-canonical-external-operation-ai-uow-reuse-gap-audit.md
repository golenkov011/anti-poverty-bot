# G461 — Canonical ExternalOperation and AI accounting UoW reuse-gap audit

Date: 2026-12-29  
Repository: golenkov011/anti-poverty-bot  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Parent: 9c70825a3ca284ceb7c75aaccaf6d35ce3d55047  
Scope: read-only source audit and documentation only. No application source, tests, SQL, schema, migration, database, provider, Telegram, runtime configuration, merge or deployment changed.

## 1. Executive result

The repository already has reusable canonical machinery for durable external effects: operation lifecycle transitions, leases, fencing versions, audit events, HMAC reference aliases, repository protocols and caller-owned transaction composition.

However, the current implementation does **not** yet support a user-scoped AI provider invocation as a first-class ExternalOperation. Reuse is therefore partial, not plug-and-play:

- The domain model and both ExternalOperation SQL schemas accept only PRODUCT, PAYMENT and OPERATIONAL.
- PRODUCT requires a generation context; scoped OPERATIONAL also requires a generation context and is locked through the product-context path.
- PAYMENT is deliberately tied to payment identity and payment-scope locking.
- TransactionPurpose and TransactionBackendSession expose no AI-accounting purpose/capability set.
- The current USER_DATA UoW includes AI consent, but not AI request lifecycle, project budget, accounting events or ExternalOperation composition.
- The current SQLite capability builder has no AI accounting composition. PostgreSQL capability composition remains absent, as documented by G422.

**Conclusion:** reuse the canonical ExternalOperation state machine, lease/fencing, audit and repository concepts, but first design a narrow AI domain/capability extension. Do not route AI calls through PAYMENT or fake a product generation context for OPERATIONAL. Do not create a second AI-only external-operation journal.

## 2. Source snapshot

All source files below were read from the active integration branch at parent `9c70825a3ca284ceb7c75aaccaf6d35ce3d55047`.

| File | Blob SHA | Relevant evidence |
|---|---|---|
| `external_operation.py` | `2e05591f9de8f427cd227d22ace19d49e714d3a0` | Domain enum, envelope invariants, lifecycle statuses and transitions. |
| `external_operation_repository.py` | `31341316a8b609f90304b8034ef9c4d74caeb3bd` | Generic operation UoW and repository contracts. |
| `external_operation_coordinator.py` | `690b3d61d71437d3961c8566cfad4012cf360907` | Domain-specific lock routing; payment requires caller-owned composed UoW. |
| `transaction_uow.py` | `3a3e417fcc79e1b6a903679839a2e17c51df3426` | TransactionPurpose, capability protocols and purpose-bound UoW contracts. |
| `transaction_manager.py` | `ef934fd8fc6e466353b9788d2d3de1381ff8b031` | Current purpose-specific composition; USER_DATA contains AI consent only. |
| `sqlite_payment_capabilities.py` | `453051a722053ef47c912ca121c6153322699671` | Concrete SQLite capability implementation and purpose allowlist. |
| `sqlite_transaction_session.py` | `769bae2b7c0806917f346b78f807817c8a8647fc` | SQLite session delegates purpose-specific capability construction. |
| `postgres_transaction_session.py` | `b1a713353d8bea847523b85c6d75e9037fa5b3a5` | PostgreSQL session has injected capability builder, not concrete AI adapters. |
| `commercial_storage.py` | `[current branch blob verified in source retrieval]` | Legacy AI tables and direct-storage reservation/settlement functions. |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | Provider request is issued by the AI adapter; no durable ExternalOperation marker is passed into it. |
| `migrations/sqlite_external_operation_schema_v1.sql` | `595e2cf9d5819cd241e8cb9de8fdf0a53b279624` | SQLite domain CHECK constraints accept only three current domains. |
| `migrations/postgres_external_operation_schema_v2.sql` | `099061ecb4b6d49be3546994035856cc689fad46` | PostgreSQL domain CHECK constraints accept only three current domains. |

Related prior design documents: G42, G183, G184, G196, G198, G202, G214, G422 and G460.

## 3. What can be reused unchanged in principle

1. **Lifecycle model:** PREPARED, CLAIMED, RUNNING, SUCCEEDED, RETRYABLE_FAILURE, UNKNOWN, NEEDS_REVIEW and CANCELLED, including guarded transitions.
2. **Execution safety:** lease token, lease expiry and monotonically increasing fencing version; stale workers cannot finalize a newer claim.
3. **Uncertainty policy:** RUNNING expiry becomes UNKNOWN; unknown outcomes are not blindly retried and require reconciliation.
4. **Audit:** immutable operation transition events and opaque actor/evidence references.
5. **Identity infrastructure:** UUID operation identity, versioned HMAC aliases and canonical fingerprint envelope, subject to an AI-appropriate identity contract.
6. **Repository boundary:** operation reads/writes can be exposed through a narrow capability inside a caller-owned transaction. The coordinator's `*_in` methods avoid opening a nested UoW.
7. **Network boundary:** provider I/O remains outside database transactions; only durable state transitions occur before and after the provider call.

These are reusable mechanisms, not proof that the AI flow is already integrated.

## 4. Why the current domains are not a safe fit

### PRODUCT

A PRODUCT envelope requires `generation_id`. The coordinator requires immutable `UserDataContext` and locks product context. An AI request is not necessarily owned by a product generation, so manufacturing this relationship would create false coupling.

### PAYMENT

PAYMENT operations require a user, canonical external-reference HMAC identity and a caller-owned payment UoW with payment-scope lock. Payment fingerprint construction also has a payment-only safe-field allowlist. AI provider spend is not a payment/refund/subscription operation and must not inherit payment authorization or lifecycle semantics.

### OPERATIONAL

A global OPERATIONAL operation can be unscoped, but then it cannot safely represent the user-scoped AI request. A user-scoped OPERATIONAL envelope requires both user_id and generation_id; the coordinator routes it through product-context locking. That is not an appropriate substitute for AI request identity and Authorization Fence semantics.

The SQLite and PostgreSQL ExternalOperation schemas repeat the same three-domain constraint. Changing only the Python enum would therefore fail at persistence boundaries.

## 5. Current UoW and adapter gap

The current `TransactionPurpose` enum has payment, refund, recovery, USER_DATA and READINESS purposes, but no AI accounting purpose.

The current USER_DATA capability set contains:
- Authorization Fence;
- privacy consent and lifecycle;
- paid follow-up and AI consent;
- diagnostic progress/finalization;
- reminder settings, expense breakdowns and financial history.

It does **not** contain:
- an AI request capability for reserve / invocation-start / settlement / unknown handoff;
- a canonical ExternalOperation capability composed for AI;
- a project-owned global budget bucket capability;
- append-only global accounting-event capability;
- an evidence-only completion capability that can settle an already-started operation after revoke/close without restoring user access.

The generic operation repository protocol is not itself a database adapter. SQLite currently composes concrete purpose-specific capabilities in its own builder. G422 confirms PostgreSQL has a session boundary but no concrete PostgreSQL capability builder or domain adapters; its fake-builder tests are not database parity evidence.

Therefore, adding an AI method to the coordinator alone would not create a working transaction path. The transaction purpose, capability contracts, composition and both backend implementations must agree.

## 6. Existing AI accounting remains a separate legacy path

Current storage defines:
- `ai_usage`, keyed by `(user_id, period)`, holding request count, token totals and reserved/actual cost aggregate;
- `ai_requests`, keyed by opaque `request_id`, holding user, period, reserve and status;
- `ai_request_reconciliation_confirmations`, keyed by request ID.

The current request status path is `reserved -> settled|failed`. `begin_ai_request()` writes the user aggregate and request row in a direct-storage transaction. `_finish_ai_request()` replaces the reserve with actual cost or releases it, then closes the request. The monthly global spend check sums `ai_usage.cost_kopecks` across user rows.

This is not yet a project-owned immutable accounting ledger. Deleting user-owned AI rows can reduce the sum used as the project budget source. G42 already describes a project-owned bucket and append-only accounting events as the separate accounting owner.

The provider adapter `answer_financial_question()` makes the network call and returns answer/usage/cost. The current call does not receive a durable operation identity or prove that an invocation-start marker was committed before network I/O.

## 7. Minimal extension boundary to design next

This is a technical candidate boundary, **not** a new owner-approved schema or implementation decision.

1. Add an AI-specific identity/domain contract to the existing canonical ExternalOperation model, preserving one operation journal. Its envelope must support a user-scoped AI operation without inventing a product generation or using payment semantics.
2. Extend the existing ExternalOperation persistence constraints and alias/audit contracts consistently for SQLite and PostgreSQL. Do not edit the existing immutable schema artifacts in place; prepare separately versioned additive migrations only after migration approval.
3. Add a purpose-bound AI accounting UoW that composes, on one connection and transaction, only the capabilities needed for:
   - T1 reserve: current Authorization Fence + consent/entitlement/quota checks, AI request identity, ExternalOperation PREPARED and project-budget reservation/event;
   - T2 invocation marker: exact operation transition to RUNNING and minimal provider/model/pricing metadata, committed before network I/O;
   - T3 evidence-only completion: exact already-started operation, provider usage/no-charge evidence, immutable accounting event, project bucket and operation settlement in one transaction;
   - reconciliation of UNKNOWN without reissuing the provider call.
4. Keep answer delivery separate. Delivery authorization must re-check current Fence/consent; accounting completion must not grant entitlement, restore consent or deliver a response.
5. Keep user quota, project provider accounting and ExternalOperation lifecycle as separate dimensions. Do not overload one status column or one aggregate to represent all three.
6. Build a full resource wait-for graph before selecting lock order. G42's candidate global-bucket-first order and later G460 boundaries must be reconciled with current Authorization Fence, lifecycle, AI request and ExternalOperation locks. No transaction may span provider network I/O.
7. Preserve the existing SQLite runtime until its AI UoW is complete and verified. PostgreSQL remains unavailable for this path until real adapters and independent-connection parity tests exist.

### Explicitly avoid

- A second AI-only external-operation journal.
- Treating PAYMENT or PRODUCT as an AI domain.
- Using a global OPERATIONAL row to hide user linkage.
- Releasing UNKNOWN budget exposure because of timeout, age, restart or deletion.
- Reconstructing actual provider cost from guessed token counts when authoritative usage evidence is absent.
- Treating ExternalOperation SUCCEEDED as a substitute for the accounting ledger's exactly-once settlement event.
- Allowing a post-revoke completion capability to create a new request, dispatch a provider call, restore consent/entitlement or send an answer.

## 8. Open gates that this audit does not resolve

- O203-06: per-user quota semantics, failed-provider allowance, period anchor and delivery-failure policy.
- D-05 / O-113: lawful purpose, minimal retained fields/linkage, access roles, retention duration and deletion/anonymization.
- Provider usage evidence: authoritative source, missing/partial usage fallback and reconciliation semantics.
- Global budget: exact bucket/event model, reservation and UNKNOWN exposure equations, request ceiling ownership.
- Lock order: complete wait-for graph across lifecycle, AI, ExternalOperation and project budget.
- SQLite/PostgreSQL: concrete adapters, atomicity, rollback, concurrency and two-connection parity.
- Answer delivery: durable response/payload retention and ambiguous Telegram send recovery.
- Migration: legacy reserved rows, historical usage loss from prior user deletion, backfill source and reconciliation status.

No legal conclusion, budget amount, pricing policy, retention period or migration strategy is inferred here.

## 9. Non-actions and verification boundary

- No application source, tests, SQL, schema or migration changed.
- No tests, compile, GitHub Actions or runtime checks were run.
- No SQLite, PostgreSQL, Neon or production database was opened.
- No AI provider or Telegram API was called.
- No deployment, service restart, merge or PR was performed.

This audit establishes a source-level architecture gap only. It does not establish that the current AI accounting flow is safe for paid production use.
