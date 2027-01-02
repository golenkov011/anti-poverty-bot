# G102 — policy-neutral DTO inventory and composed UoW capability map

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** DESIGN ONLY / NOT IMPLEMENTED  
**Основа:** G41–G44, G91–G93, G100–G101 and existing pure Protocols.

## 1. Purpose and boundary

G102 defines candidate data-transfer objects and transaction capability groupings needed to fill the pure-interface gaps identified in G101. It intentionally leaves unresolved business policies as explicit inputs.

No Python files, schemas, migrations, adapters, runtime callers or tests are changed. No database connection, compile, Actions, provider, Telegram or production action is performed.

## 2. DTO design rules

Every DTO must be immutable where it represents captured identity/evidence; validate IDs, enum values, UTC-aware timestamps and bounded strings; avoid secrets and user financial payloads; avoid hidden database/network dependencies; and use stable IDs for idempotent operations.

The DTOs below are logical contracts, not approved field-level implementation.

## 3. Candidate policy-neutral DTO inventory

### 3.1 S0 readiness DTOs

**SchemaReadinessStatus**
- READY
- MIGRATIONS_PENDING
- INCOMPATIBLE
- RESTORE_REPLAY_PENDING
- UNKNOWN

**SchemaReadinessReport**
- target_fingerprint (non-secret);
- backend_kind and environment_label;
- schema_namespace and schema_version;
- registry_version/checksum;
- applied_receipt_refs and pending_migration_ids;
- missing/extra/incompatible object codes;
- per_context_status;
- ownership_manifest_version;
- restore_epoch and deletion_replay_status;
- runtime_compatibility;
- safe_diagnostic_codes;
- checked_at.

Do not include DSN, credentials, raw SQL exception text, user IDs, financial data or exact private endpoint details.

**MigrationReceiptRef**
- migration_id/version;
- migration_run_id;
- artifact_checksum;
- target_fingerprint;
- terminal or current status;
- postcondition_digest reference.

The full durable receipt remains defined by G93.

### 3.2 C1 consent evidence DTOs

**ConsentPurpose** (candidate values, subject to owner policy)
- PRIMARY_PRIVACY
- TERMS_ACCEPTANCE
- AI_PROCESSING

**ConsentEvidenceContext**
- subject reference;
- purpose;
- policy_version;
- evidence_event_id;
- captured_at;
- source_channel/reference;
- evidence_fingerprint;
- effective-state proof reference, where derived.

**ConsentEvidenceEvent**
- event_id;
- subject reference;
- purpose;
- event kind GRANTED / REVOKED / ACCEPTED / WITHDRAWN (exact enum mapping must be approved);
- policy_version;
- occurred_at and recorded_at;
- source evidence reference;
- idempotency fingerprint.

**ConsentProjection**
- subject reference;
- purpose;
- current effective status;
- policy_version;
- last evidence event reference;
- projection_version;
- computed_at.

Important unresolved policy: whether/how ConsentEvidenceContext binds to generation is D-03. Do not add a mandatory generation_id until approved. Absence of evidence is never a grant.

### 3.3 PAY1 payment DTOs

**PaymentContext**
- user_id;
- payment_operation_id;
- exact payment/charge/payload identity where applicable;
- captured_at;
- context_fingerprint.

PaymentContext deliberately has no generation_id by default.

**PaymentIntentRecord**
- intent_id;
- user_id;
- payload identity;
- plan/product code;
- expected currency and amount in minor units;
- state/version;
- created/expiry timestamps.

**PaymentEvidence**
- payment_id;
- user_id;
- Telegram charge ID;
- provider/payment payload identity;
- currency and amount in minor units;
- plan/product code;
- provider event/query identity;
- confirmed timestamp and evidence source.

**PaymentChainReference**
- chain identity;
- user_id;
- initial charge ID;
- last confirmed charge ID;
- payload/plan identity;
- expiry and auto-renew evidence version.

**PaymentOperationReceipt**
- operation_id;
- operation kind;
- exact payment/chain reference;
- expected status/version;
- result status;
- provider evidence reference;
- audit reference.

These are field candidates only. Entitlement, refund, cancellation, renewal, retention and recovery semantics remain subject to D-01/D-04/D-09/D-10.

### 3.4 AI1 accounting DTOs

**AIAccountingEventType** (G42 event vocabulary)
- RESERVATION_CREATED
- RESERVATION_RELEASED
- RESERVATION_MOVED_TO_UNKNOWN
- PROVIDER_USAGE_CONFIRMED
- PROVIDER_NO_CHARGE_CONFIRMED
- PROVIDER_USAGE_ADJUSTMENT
- PROVIDER_REFUND_OR_CREDIT
- MANUAL_CORRECTION

**AIAccountingEvent**
- accounting_entry_id;
- operation_id;
- provider_event_key;
- event_type;
- provider_route;
- pricing_version;
- currency;
- amount_minor_units;
- occurred_at/recorded_at;
- evidence_reference;
- idempotency_fingerprint.

**AIUserQuotaEntry**
- quota_entry_id;
- user_id;
- generation_id;
- operation_id;
- quota period;
- request units;
- status;
- created_at.

**AIProviderBudgetBucket**
- provider/route and budget period;
- currency;
- reserved_cost;
- settled_cost;
- unknown_exposure;
- budget_limit;
- version.

The global provider budget and accounting events must not be keyed solely by deletable user data. Per-generation quota remains separately deletable according to approved policy.

**AIRequestContext**
- immutable UserDataContext reference;
- consent evidence references and policy versions;
- entitlement snapshot/version;
- operation_id;
- request fingerprint that excludes prompt/answer;
- provider route and pricing version;
- captured_at.

D-05 provider/data policy and D-02/D-08/D-09/D-10 remain approval gates.

### 3.5 Operational DTOs

**Clock Protocol**
- now() -> timezone-aware UTC datetime.

**OperationalQueueSummary**
- bounded aggregate counts by queue/status;
- as_of timestamp;
- source context freshness indicators;
- no prompt/answer, financial payload or secret fields.

**OperationalReadModel Protocol**
- read-only summary query with explicit allowed contexts and bounded limits;
- no mutation methods and no implicit cross-context transaction.

## 4. Composed UoW purpose model

A composed UoW is a transaction-bound capability set. One transaction manager owns one connection and one transaction. Repositories cannot open their own connection, commit, rollback or make network calls.

Candidate purposes:

| Purpose | Allowed ports | Required lock/fence | Explicitly excluded |
|---|---|---|---|
| SCHEMA_READINESS | SchemaCatalog, MigrationReceiptReader | read-only snapshot | DDL/DML, receipt writes |
| GENERATION_OPEN | Generation, ConsentEvidence | lifecycle mutex | Product/payment/provider |
| CONSENT_APPEND | ConsentEvidence, Generation fence | lifecycle mutex if D-03 requires | Payment/provider |
| PRODUCT_WRITE | Generation fence, Consent, Product | shared lifecycle mutex → generation | Payment/network |
| PRODUCT_FINALIZE_DIAGNOSTIC | Generation, Consent, Product, DiagnosticReceipt | shared lifecycle mutex → generation | AI budget/payment |
| REMINDER_AUTHORIZE | Generation, Consent, entitlement read, ReminderQueue | lifecycle mutex → generation → occurrence | Telegram send |
| REMINDER_FINISH | ReminderQueue occurrence/lease | exact lease/fencing | long lifecycle lock, Telegram |
| PAYMENT_MUTATION | PaymentRepository, PaymentOperationJournal | payment lock → exact payment/chain | generation/product |
| AI_RESERVE | Global AI accounting, Generation, Consent, AI quota/request, ExternalOperation | G41/G42 lock order | provider call |
| AI_SETTLE | Global AI accounting, AI request, ExternalOperation | canonical AI accounting lock order | Telegram send |
| AI_DELIVERY_AUTHORIZE | Generation, Consent, entitlement, AI request | lifecycle mutex → generation → consent → request | Telegram send |
| LIFECYCLE_CLOSE_STEP | Generation, Consent, LifecycleJournal, DeletionLedger | lifecycle mutex → generation → operation/step | arbitrary payment deletion |
| OPERATION_RECOVERY | narrow operation repositories | bounded per-item locks | unbounded table scans |

The capability set must be enforced by construction/type boundaries, not only comments.

## 5. Lock and transaction invariants

### Product/lifecycle
- All product writes and revoke/delete use the same durable per-user lifecycle mutex.
- Context is captured once and passed unchanged.
- Stale generation or consent context fails closed.
- Lock acquisition precedes lifecycle state reads and product writes.

### Payment
- Payment has its own lock domain.
- Payment UoW does not require generation_id by default.
- Telegram API calls remain outside the transaction.
- Exact charge/chain state transitions use CAS and stable operation IDs.

### AI
- Preserve G41/G42 order: global AI budget period row → lifecycle mutex → generation → consent → quota → AI request → external operation → accounting event.
- Provider call outside transaction.
- Unknown outcome remains UNKNOWN exposure until evidence reconciles it.
- Final delivery authorization is a separate short transaction immediately before Telegram send.

### SQLite/PostgreSQL parity
- SQLite write UoW begins before lifecycle/budget reads (BEGIN IMMEDIATE or proven equivalent).
- PostgreSQL uses approved isolation and canonical durable mutex row locks.
- All participating repositories in one atomic use case share the same connection.
- No network wait occurs inside the DB transaction.

## 6. Open policy decisions intentionally not encoded

- G34 lifecycle states and versioned procedure registry.
- D-01 payment history and retention.
- D-02 key custody and fingerprint key version.
- D-03 consent semantics and generation binding.
- D-04 payment entitlement/cancellation.
- D-05 AI provider/data/budget.
- D-06 reminder unknown-send.
- D-07/D-08 product ownership and constraints.
- D-09 payment reconciliation/refund.
- D-10 retention/access.

No field candidate above approves a policy by itself.

## 7. G101 gap closure crosswalk

| G101 gap | G102 candidate |
|---|---|
| No structured readiness report | SchemaReadinessStatus, SchemaReadinessReport, MigrationReceiptRef |
| No consent evidence DTO/context | ConsentPurpose, ConsentEvidenceContext/Event/Projection |
| No PaymentContext/PaymentRepository DTOs | PaymentContext, PaymentIntentRecord, PaymentEvidence, PaymentChainReference, PaymentOperationReceipt |
| No AI accounting DTOs | AIAccountingEvent, AIUserQuotaEntry, AIProviderBudgetBucket, AIRequestContext |
| No Clock / read model | Clock Protocol, OperationalQueueSummary, OperationalReadModel |
| No composed transaction purpose capability map | purpose matrix in section 4 |

This crosswalk defines a design candidate, not an implemented interface.

## 8. Result and next step

G102 completes the policy-neutral DTO inventory and composed UoW capability design. It does not create source code or alter runtime.

**DTO/interface design: documented.**  
**Implementation: NOT STARTED.**  
**Owner decisions: OPEN.**  
**Database/test execution authorization: NONE.**  
**Release: NO-GO.**

Next safe package: G103 may compare these DTO candidates against existing dataclasses and Protocols for naming/type collisions and propose a minimal additive source diff. The actual source-code change will be paused until explicit permission is obtained.
