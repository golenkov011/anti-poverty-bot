# G64 — diagnostic operation receipt crash-window and restore matrix

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: failure-window design only; Option B from G63 is recommended but not owner-approved. No DDL/tests/DB operations.

## 1. Invariants

For one diagnostic finalization operation:
- identity is (user_id, generation_id, operation_id);
- operation_id is a stable diagnostic_run_id created before finalization and persisted with progress;
- fingerprint digest is bound to the exact operation input and key version;
- product result and receipt are committed atomically;
- no receipt may claim success without all expected profile/snapshot/plan/task/reminder/link/progress postconditions;
- same operation ID + same fingerprint returns the same committed result references;
- same operation ID + different fingerprint is a conflict/NEEDS_REVIEW;
- generation close and product finalization serialize under the approved generation fence;
- no provider or Telegram network call occurs inside the DB transaction.

## 2. Crash-window matrix

| Window | Durable state expected | Restart/retry behavior |
|---|---|---|
| Before diagnostic_run_id is persisted | No stable run identity; no finalization writes | Start/recover flow only through explicit resume policy; do not infer identity |
| After run ID persisted, before final answer | Progress + run ID exist; no receipt | Resume same generation only if context/consent remains valid |
| After command built, before DB transaction | No product finalization writes | Retry same operation_id and fingerprint |
| After generation lock, before receipt lookup | No business writes | Transaction rollback/release lock; retry after context revalidation |
| Receipt lookup finds same ID + same digest | Existing committed result is authoritative | Return stored result references; no writes |
| Receipt lookup finds same ID + different digest | Existing receipt remains unchanged | Conflict/NEEDS_REVIEW; no overwrite or alternate plan |
| Receipt absent, before first product write | No receipt/no finalization writes | Safe retry same ID |
| After profile upsert | Transaction uncommitted; no externally visible partial state | Rollback on crash; retry same ID |
| After snapshot insert | Transaction uncommitted; no externally visible partial state | Rollback on crash; retry same ID |
| After prior tasks archived | Transaction uncommitted; no externally visible partial state | Rollback restores prior task state; retry same ID |
| After old reminders disabled | Transaction uncommitted; no externally visible partial state | Rollback restores prior reminder state; retry same ID |
| After plan revision insert | Transaction uncommitted; no externally visible partial state | Rollback; retry same ID |
| After some new tasks/reminders inserted | Transaction uncommitted; no externally visible partial state | Rollback removes all inserted tasks/reminders; retry same ID |
| After plan-snapshot link | Transaction uncommitted; no externally visible partial state | Rollback; retry same ID |
| After progress delete | Transaction uncommitted; no externally visible partial state | Rollback restores progress; retry same ID |
| After receipt insert, before commit | Receipt and product result still uncommitted | Rollback removes receipt and all product writes; retry same ID |
| Commit acknowledged by DB | Product result + receipt visible together | Return committed result; do not execute finalization again |
| Commit outcome unknown to client | DB may have committed or rolled back | Reconnect/read receipt by exact owner + operation ID; same digest returns result; absent receipt permits safe retry only after DB state is verified |
| Commit succeeded, Telegram response failed | Result + receipt committed once | Retry delivery only after current generation/consent fence; do not re-finalize |
| Response delivered, client retries duplicate update | Receipt exists | Return same result; no duplicate snapshot/plan/tasks |
| Generation closes after operation commit, before response | Product result committed; generation no longer active | Final delivery fence blocks stale data response; do not re-open generation |
| Generation close races finalization before commit | Shared mutex serializes | Either finalization commits before close begins, or close fence wins and finalization aborts; never both interleave |
| Backup captured before finalization commit | Restore contains no receipt/result from this operation | After restore, same operation may be retried if progress/run identity is present |
| Backup captured after finalization commit | Restore contains receipt + result atomically | Replay returns exact committed result; no duplicate writes |
| Restore omits receipt but contains product result (inconsistent backup) | Integrity failure | Readiness BLOCKED/NEEDS_REVIEW; never infer receipt from profile values |
| Restore contains receipt but missing referenced task/snapshot/plan | Integrity failure | BLOCKED/NEEDS_REVIEW; do not return partial result or auto-repair |
| Deletion tombstone exists for generation after restore | Generation is not eligible for product read/write | Replay deletion ledger before product workers; reject old operation |

## 3. Unknown commit outcome protocol

When the database connection fails during commit, caller must not assume rollback or success.

1. Keep the same operation_id and fingerprint in memory/retry envelope.
2. Reconnect only to the same explicitly configured database identity.
3. Run read-only exact receipt lookup by user_id + generation_id + operation_id.
4. If receipt exists and digest/key version match, validate all referenced result objects and return the committed result.
5. If receipt exists but digest differs, or references are incomplete, stop in NEEDS_REVIEW.
6. If receipt is absent, verify transaction outcome and that progress remains in expected state; only then retry same operation.
7. If DB identity cannot be proven or readiness is not READY, do not retry writes.

Do not use a heuristic query by matching income/balance/risk as the recovery authority.

## 4. Restore ordering

A restored environment must not start product workers immediately.

Required order:
1. verify DB identity and schema readiness;
2. restore the database snapshot;
3. replay external deletion ledger/tombstones under D-01/D-02/D-09;
4. reconcile lifecycle and external-operation journals;
5. verify generation state and unresolved operation receipts;
6. check receipt-to-result referential postconditions;
7. only then allow product reads/workers for ACTIVE generations.

A backup/restore test must include both sides of the finalization commit boundary and a stale operation replay after deletion.

## 5. Retention and key dependencies

- Receipt retention must cover the maximum period in which a duplicate/retry can be accepted for an ACTIVE generation.
- Closed-generation receipt disposition depends on D-08 and D-09.
- HMAC digest verification depends on D-02 key version availability and recovery.
- If key version is unavailable, receipt cannot be silently accepted or recalculated; mark NEEDS_REVIEW.
- Receipt metadata must not contain financial answers, prompt/output text, raw Telegram updates or secrets.
- A deletion tombstone must prevent a restored receipt from reviving a closed/deleted generation.

No numeric retention or key recovery policy is chosen here.

## 6. Required acceptance tests (not run)

- crash injection at every row in section 2;
- commit success + lost client acknowledgement;
- duplicate Telegram update after commit;
- same operation_id/different fingerprint;
- same operation_id/same fingerprint across process restart;
- restore before and after commit;
- receipt/result mismatch after restore;
- deletion tombstone replay before stale operation lookup;
- key version unavailable during receipt verification;
- generation close racing finalization on independent DB connections;
- SQLite/PostgreSQL parity for atomic receipt/result commit.

## 7. Next step — G65

Prepare a source-only design review of ProductRepository DTO/Protocol and fake implementation against G56/G57/G58/G63/G64, identify contract mismatches and correct only pure source artifacts. No tests or database activity.

## 8. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
