# G63 — durable diagnostic-run identity and idempotency receipt design

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: design options only; no physical schema, DDL, migration or owner approval.

## 1. Problem

G62 established that current runtime finalization has no stable operation ID or durable result receipt. Its fallback duplicate guard compares the completed profile and a recent snapshot by financial values/risk. This does not prove that the exact original diagnostic run and its plan/task batch were committed.

The pure contract now accepts operation_id + fingerprint, but production persistence and fingerprint provenance remain unresolved.

## 2. Candidate designs

### Option A — diagnostic_run_id carried only in progress/snapshot

- Generate diagnostic_run_id at diagnostic start.
- Persist it in diagnostic_progress payload.
- Copy it to financial_snapshots and/or action_plan_revisions.
- Retry looks up the exact run ID.

Advantages:
- fewest new objects;
- stable identity survives a handler restart while progress exists.

Risks:
- progress is deleted at successful finalization;
- snapshot retention currently trims to 12, so it is not a durable idempotency receipt;
- adding run ID only to snapshot/plan still requires schema changes and exact result mapping;
- a completed run can lose its idempotency evidence through retention.

Conclusion: useful run identity, but insufficient alone as the durable receipt.

### Option B — dedicated generation-scoped product operation receipt

Proposed logical object (not approved DDL): product_operation_receipts.

Candidate fields:
- user_id;
- generation_id;
- operation_id (diagnostic_run_id);
- operation_type (allow-listed value, e.g. diagnostic_finalize);
- fingerprint_digest;
- fingerprint_key_version;
- status (for the DB-only finalization, committed receipt is written atomically with result; no externally visible PREPARED state required);
- snapshot_id;
- plan_id;
- created_at;
- completed_at.

Candidate key:
- primary/unique: (user_id, generation_id, operation_id).

Rules:
- receipt and all finalization writes share one database transaction;
- operation_id absent → perform finalization and insert receipt in the same commit;
- operation_id present + same verified fingerprint → return exact stored snapshot/plan/task result references;
- operation_id present + different fingerprint → conflict/NEEDS_REVIEW; no writes;
- no raw financial answers, plan titles, Telegram message text, prompts or user identifiers beyond the ownership columns;
- result references point only to rows in the same generation;
- receipt is generation-scoped PRODUCT metadata, not payment evidence and not lifecycle-close journal;
- lifecycle close serializes with the same per-user generation mutex; closed generation cannot replay a product operation.

Advantages:
- exact committed result survives deletion of diagnostic_progress and snapshot retention;
- duplicate Telegram update after response failure returns exact original result;
- no heuristic match by balance/income/risk.

Risks/decisions:
- new table and retention policy require schema manifest update and D-08/D-07 approval;
- whether receipt is deleted with product generation or retained as minimal replay tombstone depends on D-08/D-09;
- exact task IDs must be stored or deterministically recoverable from the committed plan; storing task IDs as JSON needs schema/type/version policy.

Conclusion: strongest candidate for durable idempotency, subject to owner approval and retention/key decisions.

### Option C — reuse generation_operations lifecycle journal

This is not recommended as the default:
- lifecycle journal is designed for privacy revoke/account deletion close sagas;
- mixing routine product business operations with close/replay operations obscures state semantics and bounded-context ownership;
- G34 procedure registry is versioned for lifecycle close, not diagnostic finalization;
- retention and access rules differ.

Do not reuse generation_operations without an explicit redesign and owner approval.

## 3. Stable operation identity

Recommended identity lifecycle:
1. At diagnostic start, generate a random UUID diagnostic_run_id.
2. Persist it with diagnostic_progress before accepting the next answer.
3. Every FSM transition carries the same run ID and immutable UserDataContext.
4. Finalization command uses diagnostic_run_id as operation_id.
5. The same run ID is reused on retry/restart; a new diagnostic start gets a new ID.
6. If a legacy progress row has no run ID, only an explicit migration/start-resume rule may assign one; do not infer it from financial answers or timestamps.
7. If generation changes or closes, the old run ID is invalid for new writes.

This identity must not be a predictable combination of Telegram IDs or financial values.

## 4. Fingerprint and D-02 key custody

A plain SHA-256 hash of low-entropy financial answers can be vulnerable to offline guessing if the digest is exposed. The production fingerprint should be keyed (HMAC) over canonical operation input, with:
- canonicalization version;
- HMAC key version;
- digest only in the receipt;
- no raw answers/prompts/text in the receipt;
- stable key custody, rotation and recovery.

D-02 must define key ownership, storage, rotation, recovery and compromise response before this is implemented. No HMAC key should be generated or stored as part of this design task.

Fingerprint input should bind:
- operation type;
- user_id and generation_id;
- diagnostic_run_id;
- immutable run version;
- exact snapshot/plan/task output identities or a canonical digest of the finalization command.

Do not store raw financial answers in the generic lifecycle/external-operation journals.

## 5. Atomic transaction protocol

Proposed transaction:

1. Acquire/validate exact active UserDataContext and generation mutex.
2. Read receipt by (user_id,generation_id,operation_id).
3. If receipt exists, verify fingerprint/key version and return its exact result references.
4. If receipt absent, validate current progress row and diagnostic_run_id.
5. Validate all command DTOs and same-generation parent/child identities.
6. Upsert profile.
7. Insert snapshot.
8. Archive prior plan/tasks and disable prior task reminders.
9. Insert plan revision, tasks and new task reminders.
10. Insert plan-diagnostic link.
11. Delete exact progress row.
12. Insert COMPLETED receipt with exact result references and fingerprint digest.
13. Commit once.

Failure at any step before commit rolls back all writes and receipt. Commit success followed by Telegram response failure leaves one durable receipt; retry returns the exact same result. No Telegram/provider call occurs inside this transaction.

## 6. Retention and deletion questions

Owner decisions required:
- retain receipt for entire active generation, or longer;
- whether closed-generation receipts are deleted, minimized or retained as replay tombstones;
- how backup restore replays deletion events before any receipt can be read;
- how to prove a stale operation_id cannot be replayed after generation closure;
- whether task result IDs are stored in normalized child rows or compact versioned JSON.

Do not select a numeric TTL in this design. D-08 and D-09 must settle retention, backups and deletion replay.

## 7. Required schema manifest changes after approval

If Option B is selected:
- add product_operation_receipts to G25 ownership manifest as PRODUCT;
- add exact composite PK/unique constraint and indexes to G49 manifest;
- define SQLite/PostgreSQL types/nullability/defaults identically at logical level;
- include HMAC key version and digest format;
- define foreign-key or equivalent same-generation result-reference constraints;
- update G46 migration registry/readiness contract;
- include operation receipt in G51/G52 dependency order and deletion/retention mapping;
- add read-only readiness and migration postconditions.

No file in the current physical schema manifest is modified by this proposal.

## 8. Decision required

Recommended design direction: Option B with diagnostic_run_id generated at run start and a generation-scoped receipt committed atomically. This is a technical recommendation, not an owner approval. D-02, D-07, D-08 and D-09 must be closed before implementation.

## 9. Next step — G64

Prepare a failure-window matrix for Option B: crash before transaction, during each write, after receipt insert but before commit, after commit before response, and during backup restore. Specify exact receipt/result state and replay behavior. No DDL or test execution.

## 10. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
