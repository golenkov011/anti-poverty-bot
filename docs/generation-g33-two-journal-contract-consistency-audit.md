# G33 — cross-contract consistency audit for the two journals

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static source/document audit; no adapter, executable DDL, database, runtime test or deployment change.

## 1. Scope

Compared current branch versions of:
- generation_models.py / generation_repository.py (G0/G1);
- external_operation.py / external_operation_repository.py / external_operation_coordinator.py (G15-G17);
- G5 lifecycle journal and recovery design;
- G2 SQLite and G3 PostgreSQL adapter designs;
- G29/G30 two-journal boundary and adapter acceptance;
- G31 lifecycle contract;
- G32 physical schema contract;
- G25 table ownership manifest.

Purpose: detect name drift, ownership leaks, missing constraints and gaps between typed Python contracts, repository protocols and proposed physical schema. This audit is static; source code is not yet a production implementation.

## 2. Findings resolved in this pass

### G33-R1 — stale lifecycle table name in PostgreSQL design

Finding: G3 still used generation_operation_intents in its lock order and draft schema after G29/G30 had selected generation_operations.

Resolution:
- replaced both stale references in docs/generation-postgres-adapter-design.md;
- marked its early minimal operation schema as historical G1 sketch superseded by G31/G32;
- verified zero remaining generation_operation_intents references in G3.

### G33-R2 — generation_no was not physically bound to the exact parent

Finding: G31/G32 said generation_no must match the parent generation, but the proposed FK covered only (user_id,generation_id). That allowed a mismatched generation_no value unless checked elsewhere.

Resolution:
- parent user_data_generations now requires UNIQUE(user_id,generation_id,generation_no);
- generation_operations now references that exact three-column key;
- both G31 and G32 updated.

### G33-R3 — lifecycle audit could point to a step from another operation

Finding: an FK on step_id alone would prove that the step exists, not that it belongs to the audit event's operation_id.

Resolution:
- generation_operation_steps requires UNIQUE(operation_id,step_id);
- generation_operation_audit uses optional composite FK (operation_id,step_id);
- G31 and G32 updated.

### G33-R4 — lifecycle notification worker crash window was underspecified

Finding: lifecycle outbox had a sending state and fencing token, but no complete lease expiry/recovery contract. A process could crash after Telegram accepted the message but before delivered_at was committed.

Resolution:
- lifecycle outbox now specifies lease_owner, lease_token, lease_until, fencing_version, row_version, attempt_count and last_attempt_at;
- delivery result requires exact notification_id + lease_token + fencing_version + expected row_version CAS;
- expired SENDING becomes DELIVERY_UNKNOWN, not PENDING;
- reconciliation is separate from lifecycle cleanup and deletion-ledger operations.

### G33-R5 — external audit domain could drift from its parent operation

Finding: external_operation_audit stores domain as well as operation_id, but the draft schema linked only by operation_id.

Resolution:
- external_operations now requires UNIQUE(operation_id,domain);
- external_operation_audit uses composite FK (operation_id,domain).

### G33-R6 — external notification table could be mistaken for a full delivery outbox

Finding: ExternalOperationNotification contains created_at/delivered_at/delivery_unknown; ExternalOperationUnitOfWork exposes enqueue_notification only. There is no claim/send/ack contract or delivery worker.

Resolution:
- G32 explicitly classifies external_operation_notifications as a durable notification-intent ledger only, not a complete delivery outbox;
- no delivery worker may be implemented against it until DTO, UoW, coordinator, state machine and schema are extended together.

## 3. Remaining source-to-schema blockers

| ID | Gap | Current evidence | Required before adapter |
|---|---|---|---|
| B1 | Lifecycle operation DTO remains G1-minimal | GenerationOperationRecord lacks generation_no, procedure_version, row_version, current_step, retry metadata, reviewed metadata | Introduce typed lifecycle operation/step/audit/outbox models and validators; preserve compatibility or version migration |
| B2 | Lifecycle repository lacks durable step/audit/outbox methods | GenerationUnitOfWork has only generation + minimal operation methods | Add typed UoW methods for exact step claims, fencing/CAS, append-only audit, notification lease/ack and bounded recovery |
| B3 | Aggregate lifecycle operation state machine unresolved | GenerationOperationStatus has PREPARED/CLOSING/LEDGER_PENDING/APPLIED/COMPLETED/NEEDS_REVIEW; G5 does not normatively map every procedure action to these states | Approve explicit transition matrix and operation/step relationship before CHECK/adapter |
| B4 | Lifecycle procedure compatibility unresolved | G5 requires versioned procedure graph; no executable allowlist/compatibility registry exists | Define immutable versioned procedure definitions, dependencies, skip reasons and recovery compatibility |
| B5 | External lease owner persistence not explicit | claim_operation accepts owner_id and returns ExternalOperationLease(owner_id,...); ExternalOperationRecord stores token/expiry but not owner_id | Decide whether owner_id is persisted. If yes, add lease_owner to record/schema and clear it atomically; if no, document it as caller-only diagnostic metadata and prove no recovery behavior depends on it |
| B6 | External lease expiry API is weaker than full fencing contract | expire_operation_lease accepts operation_id/now/audit, without expected lease token/fencing version; ExternalOperationRecord has no row_version | Strengthen expiry CAS with exact expected status/token/fencing (and row_version if added); audit and transition must roll back together on stale worker |
| B7 | External unknown reconciliation CAS needs exact lease generation | reconcile_unknown accepts expected_status but no expected fencing_version | Include expected fencing_version and exact operation/domain; reject stale concurrent reconciliation and append audit atomically |
| B8 | External operation row lock is implicit | coordinator reads get_operation before calling transition/expiry/reconcile; protocol does not expose a named lock_operation | Specify that each mutating UoW method obtains/validates exact operation row lock or uses one atomic UPDATE CAS with exact predicates and rowcount=1 |
| B9 | SQLite/PostgreSQL adapters do not exist | G2/G3 are designs only; no generation SQLite/Postgres adapter module | Implement only after B1-B8 and owner/legal decisions; no implicit DDL |
| B10 | Audit and outbox retention/access are unresolved | G31/G32 specify append-only intent, but not approved roles, retention, deletion exceptions or recipient hash policy | Owner/legal decision and backup/restore treatment before DDL |
| B11 | G25 remains provisional | 37 logical tables; several REVIEW/BLOCKED/MIXED_QUARANTINE rows and owner decisions remain | Explicit owner approval; no schema migration from provisional classifications |

## 4. Important boundary confirmations

- generation_operations is the lifecycle operation journal. It always belongs to a generation and is not the payment source of truth.
- external_operations supports PRODUCT, PAYMENT and OPERATIONAL domains. PAYMENT has user_id but no generation_id and uses the independent payment mutex.
- payment tables, AI usage reservations, consent evidence and deletion ledger remain separate bounded contexts.
- generation_user_locks is a persistent PostgreSQL mutex. SQLite write UoW serializes through BEGIN IMMEDIATE; no separate SQLite mutex table is required.
- The generic external notification-intent table is not interchangeable with generation_notification_outbox.
- No journal may store raw prompts, financial answers, Telegram charge IDs, invoice payloads, access tokens, DSNs or connection strings.
- UNKNOWN/DELIVERY_UNKNOWN is never automatically treated as a confirmed failure.

## 5. Corrected document state

The following current branch files were updated and read back:
- docs/generation-postgres-adapter-design.md — stale table name removed; early schema marked historical.
- docs/generation-g31-lifecycle-journal-contract-alignment.md — composite parent/step ownership and lifecycle notification recovery constraints.
- docs/generation-g32-two-journal-physical-schema-contract.md — matching physical constraints and explicit external notification-intent boundary.

G25 was inspected as JSON: 37 logical table entries. Its table names already cover the lifecycle and external journal tables. G25 remains provisional; this audit does not approve it.

## 6. G34 implementation order

Do not start database adapters yet. Next source-only steps:

1. Define lifecycle aggregate state transition matrix and versioned procedure/step registry (B3/B4).
2. Add immutable typed lifecycle operation, step, audit and notification records, including validation and pure transition functions (B1).
3. Extend GenerationUnitOfWork with exact CAS, claim/lease expiry, append-only audit, lifecycle outbox claim/ack and bounded scans (B2).
4. Strengthen external operation lease expiry/reconciliation CAS and settle lease_owner persistence (B5-B8).
5. Add synthetic unit/contract tests for these pure contracts and fake repositories. Do not execute tests until the existing permission/date gate is met.
6. Only then derive executable SQLite/PostgreSQL DDL and adapter parity suites, after owner/legal blockers are resolved.

## 7. Verification and safety

- Static GitHub read/write/readback only.
- No Python runtime tests or pytest executed.
- No GitHub Actions executed.
- No database connections, SQL DDL, migrations or live data reads.
- No Neon, Infrlo, production environment, secrets, bot polling or deployment touched.
- No PR merge, retarget, close or draft-status change.
- PR #8 workflow remains unchanged.
