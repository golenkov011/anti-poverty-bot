# G103 — collision review and minimal additive source patch plan

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC SOURCE REVIEW / PATCH NOT APPLIED  
**Reviewed files:** generation_models.py, generation_repository.py, product_repository.py, reminder_repository.py, external_operation.py, external_operation_repository.py, external_operation_coordinator.py.

## 1. Purpose

G103 checks G102 DTO candidates against the actual existing declarations and proposes the smallest additive source change set. It avoids duplicating existing types and avoids changing established contracts before owner policy is approved.

No source code was modified. No module was imported or executed. No tests, compile, Actions, DB, migration, production or deployment operation was performed.

## 2. Source baseline

| File | Current blob SHA |
|---|---|
| generation_models.py | d81ae490e2e7f8b9386bd45042cf7b33520f96e4 |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab |
| external_operation.py | 18ab2b92b7b81efc3832c8810d95fb812cead97a |
| external_operation_repository.py | 8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0 |
| external_operation_coordinator.py | 6cfc0eb0027c28ee43996a2698cce61a9c0679f0 |

These are point-in-time identities. Before any authorized patch, refetch each target file and verify its current blob SHA; do not apply a patch against a stale source baseline.

## 3. Collision and reuse findings

### 3.1 Reuse existing types; do not duplicate

| G102 concept | Existing declaration | Decision |
|---|---|---|
| Immutable generation context | generation_models.UserDataContext | Reuse unchanged; do not create a second context DTO |
| Generation state and close reason | generation_models.GenerationState / GenerationCloseReason | Reuse; lifecycle procedure policy remains G34-gated |
| Generation operation identity/fingerprint | GenerationOperationFingerprint and GenerationOperationRecord | Reuse for generation journal only; do not conflate with payment/AI ledger event identity |
| Product owner key | product_repository.ProductOwnerKey | Reuse for PRODUCT repositories; do not treat as shared lifecycle mutex |
| Reminder occurrence/lease/receipt/authorization | reminder_repository existing DTOs | Reuse; do not duplicate in an application-common module |
| External operation envelope/record/status | external_operation existing declarations | Reuse; do not encode payment or AI accounting amounts in this generic journal |
| External operation lease/audit/notification | external_operation_repository existing DTOs | Reuse; no second generic external-operation model |

### 3.2 Genuine additive gaps

- Structured readiness DTO and per-context readiness report.
- Purpose-specific consent evidence DTOs and repository Protocol.
- PaymentContext and payment-specific repository DTOs/Protocol.
- Global provider accounting event/bucket DTOs and AI accounting Protocol.
- Canonical AI request coordination Protocol/ports.
- Clock Protocol and bounded OperationalReadModel Protocol.
- Composed transaction-purpose capability contract, without adapter-owned connection management.

### 3.3 Existing contracts that should not be broken in the first additive slice

- GenerationRepository.schema_ready() -> bool.
- ExternalOperationRepository.schema_ready() -> bool.
- Existing ProductRepository/ProductPlanRepository/ExpenseBreakdownRepository/ReminderSettingsRepository signatures.
- ReminderQueueRepository and ReminderDeliveryGateway signatures.
- ExternalOperationRepository and ExternalOperationCoordinator semantics.

Readiness should be introduced as a structured additive contract first. Retiring bool methods requires a separate adapter/caller migration and compatibility proof.

## 4. Proposed minimal additive file set

The proposed patch creates new pure modules rather than expanding existing domain files with unrelated concerns.

| New file | Contents | Depends on |
|---|---|---|
| readiness_contracts.py | SchemaReadinessStatus, MigrationContextRef, MigrationReceiptRef, SchemaReadinessReport, ReadinessRepository Protocol | stdlib only |
| consent_repository.py | ConsentPurpose, ConsentEvidenceContext, ConsentEvidenceEvent, ConsentProjection, ConsentEvidenceUnitOfWork/Repository Protocol | generation_models only for optional context reference; D-03 binding left unresolved |
| payment_repository.py | PaymentContext, PaymentIntentRecord, PaymentEvidence, PaymentChainReference, PaymentOperationReceipt, PaymentUnitOfWork/PaymentRepository Protocol | stdlib only; no generation_id |
| ai_accounting_repository.py | AIAccountingEventType, AIAccountingEvent, AIUserQuotaEntry, AIProviderBudgetBucket, AIAccountingUnitOfWork/Repository Protocol | stdlib only; operation IDs may reuse UUID type |
| ai_request_contracts.py | AIRequestContext, AIRequestState, AIRequestRepository Protocol, AIRequestCoordinator port contracts | generation_models.UserDataContext and consent evidence references; no prompts/answers |
| application_ports.py | Clock Protocol, OperationalQueueSummary, OperationalReadModel Protocol | stdlib only |
| transaction_uow.py | TransactionPurpose, composed transaction capability Protocols, transaction manager boundary | forward references to domain UoW Protocols; no driver imports |

The exact DTO field types and method signatures should be reviewed in the proposed source diff before application. This file set is intentionally additive and does not create database adapters.

## 5. Type and dependency constraints

### Readiness
- Use StrEnum for stable machine-readable status values.
- Timestamps must be timezone-aware.
- Report must not expose DSNs, credentials, raw SQL errors, private endpoint details or user data.
- Per-context status must be represented by a bounded immutable tuple, not a mutable dictionary stored inside a frozen DTO.
- Keep existing bool readiness methods until all adapters and callers migrate.

### Consent
- Purpose values are distinct; absence is not consent.
- Evidence is append-only at the contract level.
- Policy version and event identity are explicit.
- Do not require generation_id until D-03 is approved.
- Do not invent historical evidence or auto-grant consent.

### Payment
- PaymentContext has no generation_id by default.
- Amounts are integer minor units with explicit currency.
- Telegram API and provider/network calls are never part of a repository UoW.
- Exact charge, payload, currency and amount evidence is required for entitlement transitions.
- D-01/D-04/D-09/D-10 remain open.

### AI accounting/request
- Keep user quota, global provider accounting, external operation journal and lifecycle journal as separate ledgers.
- AI provider budget survives deletion of product/user quota records.
- Never put prompts, answers, diagnostic answers, secrets or raw provider payloads in operational DTOs.
- UNKNOWN exposure remains durable until evidence-based reconciliation.
- Provider pricing/data policy remains D-05-gated; key custody remains D-02-gated.

### Composed UoW
- One transaction manager owns one connection and one transaction.
- Repositories receive transaction-bound UoW capability; they do not open connections or commit.
- Purpose-specific capabilities prevent accidental access to unrelated contexts.
- No network calls, Telegram calls or provider calls inside UoW.
- Keep G41/G42 AI lock order and G91 transaction composition rules unchanged.

## 6. Proposed patch order

1. readiness_contracts.py and application_ports.py — policy-neutral, no domain persistence changes.
2. consent_repository.py — only after owner approves D-03 evidence semantics; a policy-neutral skeleton can exist, but no generation binding may be assumed.
3. payment_repository.py — only after D-01/D-04/D-09/D-10 decisions define exact payment semantics.
4. ai_accounting_repository.py and ai_request_contracts.py — only after D-02/D-05/D-08/D-09/D-10 and G42/G44 review.
5. transaction_uow.py — only after the actual constituent Protocols and transaction-purpose matrix are accepted; do not introduce a generic unrestricted UoW.

The additive modules can be authored in separate commits, but their interfaces must not be presented as implemented persistence or runtime behavior.

## 7. Permission boundary

The next source-level action would create the pure DTO/Protocol modules listed in section 4 on the existing integration branch only.

That action would:
- add source files only;
- not modify bot.py, commercial.py, main.py, storage.py or commercial_storage.py;
- not add adapters or migrations;
- not connect to SQLite/PostgreSQL/Neon;
- not run imports, compile, tests or GitHub Actions;
- not touch production, Infrlo, Telegram, provider credentials or deployment;
- not merge/retarget/close/change PRs.

**This source-code change has not been applied. Explicit owner approval is required before creating these files.**

## 8. Result

The review found substantial reusable foundations and no reason to duplicate UserDataContext, ProductOwnerKey, reminder DTOs or external-operation DTOs. The smallest safe path is additive, domain-separated modules, with readiness/Clock first and policy-gated consent/payment/AI interfaces afterward.

**Static review: complete.**  
**Source patch: NOT APPLIED.**  
**Tests/compile/Actions: NOT RUN.**  
**Database/production: untouched.**  
**Caller closure: 0 proven.**  
**Release: NO-GO.**
