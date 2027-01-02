# G394 — Reconciliation of ExternalOperation schema scope with approved Option A

Дата: 2026-12-28  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Исходный HEAD: c7895e7074d1a105dfb09ea73312e9ccd940183d (G393)  
Тип работы: documentation-only decision reconciliation; no code or SQL changes.

## 1. Purpose

G394 reconciles G393's two schema-scope alternatives with the earlier owner-approved ExternalOperation direction:
- G148 Option A;
- G149 Option A exact implementation plan;
- G153 O150-01..08 owner approval record;
- G154 approved ExternalOperation contract refinement.

The prior approvals are the controlling decisions. G393's alternatives must not be interpreted as permission to create a second payment-only journal.

## 2. Controlling owner-approved decisions

### 2.1 Generic ExternalOperation, not a second payment journal

G149 records that the owner approved G148 Option A:
- implement the existing generic ExternalOperation persistence contract;
- use one generic operation model and one persistent journal for all domains;
- refund and auto-renew cancellation use PAYMENT-domain operations;
- no second payment-specific operation table/journal;
- operation and payment finalization must share one physical connection/transaction.

G153 confirms that Option A remains the approved architecture direction. It does not approve schema execution, adapter implementation or production activation.

### 2.2 Narrow Payment UoW

G153 O150-07 and G154 also require:
- purpose-bound Payment + ExternalOperation capabilities;
- one physical connection/transaction;
- no nested UoW and no network call inside the transaction;
- separate read-only readiness purpose;
- no unrelated AI/product/reminder/lifecycle capabilities inside the Payment UoW;
- readiness exposes no mutating methods.

These rules govern capability exposure and runtime privileges, not the domain breadth of the generic ExternalOperation schema.

## 3. Reconciliation of G393 alternatives

### Path A — full generic ExternalOperation schema

<badge color="success">Recommended and consistent with approved Option A</badge>

Preserve the full generic schema model from the existing SQLite artifact:
- external_operations supports PRODUCT, PAYMENT and OPERATIONAL domains;
- identity aliases remain versioned HMAC aliases;
- audit events remain append-only;
- notification outbox table remains part of the generic schema contract;
- all ten declared indexes remain in the full schema inventory;
- Authorization Fence and schema ledger remain the separate G374/G376 artifacts.

Current Payment runtime still receives only the narrow PaymentExternalOperationCapability. Schema existence does not imply runtime access:
- Payment capability can access only its approved PAYMENT operations, alias records and audit transitions;
- no Payment UoW notification enqueue/delivery API is added;
- no Payment UoW PRODUCT generation lock or broad queue scan is added;
- notification/outbox and PRODUCT/OPERATIONAL paths receive no runtime grants until their own purpose-bound capability and caller path are separately approved.

This preserves the approved single generic journal without widening the Payment UoW.

### Path B — Payment-only PostgreSQL schema

**Not selected as the architecture direction.** If implemented as a separate payment-only journal or a schema that rejects PRODUCT/OPERATIONAL domains, it conflicts with the approved generic Option A and is not authorized.

A future migration may be deployed in ordered stages, but staging the creation of one generic schema is not the same as defining a separate Payment-only journal. Any staged migration must preserve the same generic ExternalOperation identity, domain and operation model, and the final schema fingerprint must describe the full approved scope.

## 4. Corrected schema and capability boundary

| Concern | Generic schema baseline | Current Payment runtime capability |
|---|---|---|
| ExternalOperation domains | PRODUCT, PAYMENT, OPERATIONAL | PAYMENT only |
| Operation identity | generic domain/provider/type/HMAC identity | exact PAYMENT identity only |
| Operation status/lease/audit | generic state machine and append-only audit | PAYMENT operation transitions |
| Identity aliases | all generic operation domains | PAYMENT aliases only |
| Notifications | generic outbox table and uniqueness | not exposed |
| Due-operation scans | generic future/operator capability | not exposed |
| Unresolved-operation scans | separate bounded operator/read-only surface | existing direct SQL path remains to be migrated |
| Product generation lock | generic PRODUCT context contract | not exposed |
| Schema readiness | separate read-only purpose | not exposed as Payment capability |

The schema is generic. The capability surface remains narrow. PostgreSQL GRANTs must be derived from actual runtime SQL and the exact purpose/actor; they must not be inferred from the number of tables in the schema.

## 5. Index treatment

G393 classified indexes into active and broader/future query families. G394 clarifies:
- keep all ten indexes in the full generic schema baseline to preserve the immutable SQLite artifact's object inventory and readiness contract;
- keep index usage classification in the query/index audit;
- unused indexes do not grant any additional application privilege;
- do not expose broad scans simply because their indexes exist;
- any future index change requires query-plan evidence and a new versioned migration/fingerprint, not an edit to the immutable artifact.

The PostgreSQL fingerprint must include all ten indexes even if current Payment runtime does not call every query pattern.

## 6. PostgreSQL migration and fingerprint consequence

The proposed PostgreSQL schema lineage remains:
- G374/G376 baseline: Authorization Fence + schema ledger, schema version 1;
- next additive generic ExternalOperation migration: proposed predecessor version 1 and resulting version 2.

The new artifact must create the four missing generic tables:
- external_operations;
- external_operation_identity_aliases;
- external_operation_audit_events;
- external_operation_notifications.

It must include the approved constraints, FKs, ten indexes and immutable audit enforcement. It must not recreate schema_migrations or user_authorization_fences.

Migration key remains unassigned until the executable artifact is authored and its exact bytes are hashed. The schema version proposal 1→2 is a design dependency, not an execution authorization.

G377-R2 v1 remains the exact two-table fingerprint baseline. A new versioned fingerprint context must include the full generic schema and its constraints/indexes/functions/triggers. Do not silently extend the old v1 inventory.

## 7. UUID and adapter mapping correction retained from G393

Native PostgreSQL UUID remains the preferred mapping proposal for UUID domain identifiers, subject to explicit adapter normalization:
- accept native uuid.UUID values unchanged;
- parse canonical strings;
- reject other values;
- bind UUIDs consistently.

The PostgreSQL adapter must update only mutable operation-state columns during state transitions. Immutable envelope identity/fingerprint/workflow fields must not be rewritten. Alias and audit inserts must use explicit ON CONFLICT targets and verify exact existing content.

These are design requirements only; no source code is authorized by G394.

## 8. Required next approval packet

The architecture direction is already selected. The next approval request should be narrow and concrete:
1. approve authoring a PostgreSQL 17 source-only DDL artifact for the four generic ExternalOperation tables, constraints, FKs, ten indexes and immutable audit function/triggers;
2. approve static structural tests for that exact artifact;
3. keep migration execution, target inspection, Neon connection, role grants, bootstrap, adapters, runtime switch and production deployment separately gated.

Before asking for that source-only approval, the artifact design must be checked against:
- G392 PostgreSQL type mapping;
- G393 query/index and capability-scope findings;
- G376 ledger and G377 fingerprint requirements;
- G381 role/ownership least-privilege boundary.

## 9. Explicit non-authorizations

G148 Option A approval and G153 O150 decisions do not authorize:
- PostgreSQL DDL execution or migration runner implementation;
- Neon catalog inspection or DB connection;
- exact target/schema/role selection;
- ExternalOperation adapter implementation;
- notification worker implementation;
- runtime grants or payment enablement;
- production database changes, merge, PR or deployment.

No source, SQL, database or configuration changes were made in G394.

## 10. Verdict

Use the full generic ExternalOperation schema as the architecture baseline, consistent with the previously approved Option A. Keep the Payment UoW strictly narrow; generic schema breadth must not become broad runtime permissions.

G393's Payment-only schema path is not the selected architecture if it creates a second or domain-restricted journal. The next step is a separate, narrowly scoped owner approval for source-only PostgreSQL ExternalOperation DDL and structural tests.
