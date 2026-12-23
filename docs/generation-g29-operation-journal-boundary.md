# G29 — operation journal schema boundary reconciliation

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: static contract reconciliation. No DDL, adapter, DB or runtime changes.

## 1. Confirmed naming/schema mismatch

Three source contracts describe overlapping but not identical persistence concepts:

1. G2 SQLite generation adapter draft names a simple idempotency table generation_operation_intents. It stores operation_id, user_id, generation_id, operation code, status, fingerprint and timestamps.
2. G5 durable generation lifecycle journal names generation_operations + generation_operation_steps, plus generation audit and notification outbox. Its operation row carries immutable lifecycle identity/procedure and aggregate status; steps model close-saga work.
3. G16–G17 external-operation repository is a broader provider-side-effect journal with domains PRODUCT, PAYMENT and OPERATIONAL. PAYMENT explicitly has no product generation_id and uses an independent payment lock. It has operation lease/fencing, audit events and notification records.

G25 currently lists G5 generation_operations/steps/audit/outbox but does not yet list the G16 external-operation persistence tables. These contracts must not be collapsed silently.

## 2. Recommended logical separation

Keep two journals with explicit responsibilities:

### A. Generation lifecycle journal
Canonical operation table: generation_operations.
- Replace the older G2 draft name generation_operation_intents; do not create both as duplicate sources of truth.
- Keep generation_operation_steps for ordered close/revoke/delete saga steps.
- Keep generation_operation_audit and generation_notification_outbox.
- Every operation belongs to an exact generation; composite FK to (user_id,generation_id).
- Purpose: generation opening/closing, deletion-ledger workflow, cleanup and restore/replay.

### B. External side-effect journal
Add:
- external_operations;
- external_operation_audit;
- external_operation_notifications.

This journal covers provider actions whose identity/scope differs by domain:
- PRODUCT: exact user + generation;
- PAYMENT: exact user/payment context, generation_id absent;
- OPERATIONAL: global or explicit user/generation scope.

It does not replace payment source-of-truth tables, AI usage reservation ledger or generation lifecycle saga journal. It records side-effect identity, lease/fencing, safe result and reconciliation status only. No raw prompt, financial answers, charge ID, invoice payload or token.

## 3. Why separate tables are safer for the first implementation

- Generation lifecycle operations have a composite generation FK and step dependency graph.
- External operations can be PAYMENT-scoped without generation_id.
- The lock order differs: lifecycle mutex → generation → lifecycle operation vs payment mutex → exact payment/chain → external operation.
- G16 prohibits acquiring payment lock after generation lock or vice versa.
- A single polymorphic table would require nullable generation_id, domain-specific FK/check constraints, separate lock protocols and more complex retention/access policy. This is possible only after a unified schema review; it is not the current contract.

## 4. Required contract corrections

1. Update G2 SQLite draft table name from generation_operation_intents to generation_operations and extend columns to the G5 immutable operation identity/procedure/status contract.
2. Preserve G5 step/audit/outbox tables for lifecycle saga.
3. Add external_operations/audit/notifications to the provisional table ownership manifest as OPERATIONAL, with separate domain/scope constraints.
4. Keep ai_requests/ai_usage separate from both journals; correlate by opaque request reference only after D-05.
5. Keep payment source tables separate; external operation records must not store charge IDs or payment payloads.
6. Ensure no table is created twice under alternate names and no journal becomes a second quota/billing ledger.

## 5. Remaining decisions and implementation gates

- D-02 key custody for protected external references;
- D-03 audit/consent evidence retention and access;
- D-04 payment retention and pending checkout;
- D-05 AI request/reservation correlation and unknown outcomes;
- D-07 legacy mapping/quarantine;
- D-08 exact test DB identity/permission;
- D-09 backup/restore and replay ordering.

This reconciliation is an architecture recommendation, not owner approval. No schema or adapter implementation is authorized by this document.

## 6. Next
G30: update the G2 draft schema and G25 provisional ownership manifest to reflect the two-journal boundary, then create an adapter acceptance matrix for each journal separately. Do not execute DDL or open a database.
