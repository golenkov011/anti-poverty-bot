# G57 — J1/J2 failure-mode, idempotency and recovery matrix

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: failure-mode design only; no runtime tests or DB operations executed.

## 1. Purpose

G57 defines expected durable state and safe retry behavior for the future context-bound J1/J2 repositories in G56. It is an acceptance-test specification, not evidence that these guarantees currently exist.

All scenarios assume:
- immutable UserDataContext captured once;
- approved generation lifecycle mutex/fence;
- one transaction per atomic business operation;
- stable operation/event identity for retries;
- exact CAS/rowcount checks;
- SQLite/PostgreSQL adapters implement equivalent logical behavior;
- no external network/Telegram call inside DB transaction.

## 2. Failure matrix — diagnostic finalization (J1)

| Failure point / race | Required persisted state | Retry/recovery |
|---|---|---|
| Context generation is missing, closed or mismatched before transaction | No writes | Reject; caller must restart scenario and capture a valid context |
| Consent version differs from captured context | No writes | Reject and require current consent flow |
| Saved diagnostic progress is corrupt or at wrong step | No profile/snapshot/plan mutation | Fail closed; preserve evidence for controlled repair |
| Failure after profile upsert but before snapshot insert | Entire UoW rolled back | Retry with same operation identity |
| Failure after snapshot insert but before plan revision | Entire UoW rolled back | Retry with same operation identity |
| Failure after plan revision but before tasks/reminders/link | Entire UoW rolled back | Retry; no orphan plan |
| Failure after tasks but before plan-snapshot link | Entire UoW rolled back | Retry; no unlinked tasks |
| Failure before progress delete/commit | Entire UoW rolled back | Retry; progress remains available |
| Commit succeeds but Telegram response fails | Completed diagnostic and all related records remain committed exactly once | Re-read exact operation result and re-deliver only after final generation/consent fence; do not re-run finalization blindly |
| Duplicate Telegram update arrives concurrently | One finalization operation commits; duplicate sees same operation result or safe no-op | Stable update/operation idempotency key |
| Same user starts a new generation during an old diagnostic FSM | Old FSM context rejected | Clear stale draft; never redirect old answers into the new generation |
| Process restarts mid-diagnostic before finalization | Durable progress remains in exact generation if storage commit completed | Resume only if generation is still active and consent version matches |
| SQLite transaction/connection fails | Rollback; no partial profile/plan state | Reopen and retry same operation after error classification |
| PostgreSQL transaction serialization/lock conflict | No partial state; conflict reported | Retry only with bounded policy and same operation identity |

Required idempotency key proposal: stable operation ID bound to user_id + generation_id + diagnostic completion event. Do not rely solely on absence of a progress row as the idempotency proof.

## 3. Failure matrix — snapshots and history

| Failure/race | Required state | Safe behavior |
|---|---|---|
| Snapshot insert succeeds but response delivery fails | Snapshot exists once | Read by exact snapshot_id and generation; fence before response |
| Duplicate completion event | One snapshot for one completion operation | Unique idempotency identity, not heuristic equality of balances/risk alone |
| Retention trim runs concurrently with new snapshot | At least newest 12 within the same generation according to policy | Serialize or use deterministic ordered cleanup; never trim another generation |
| Snapshot lookup races generation close | Query result may be stale | Final delivery fence blocks response after close |
| Same user has multiple generations | History returns only selected context generation | No user_id-only list query |

## 4. Failure matrix — plan revision and task creation (J2)

| Failure/race | Required persisted state | Retry/recovery |
|---|---|---|
| Plan revision inserted, task insert fails | Whole plan UoW rolled back | Retry same plan operation |
| Some tasks inserted, reminder insert fails | Whole plan UoW rolled back | Retry; no task without required reminder |
| Plan-snapshot link fails | Whole plan UoW rolled back | Retry; no orphan plan |
| Duplicate plan generation request | One plan revision per operation | Stable operation ID and unique (user,generation,operation) idempotency key |
| Previous plan belongs to another generation | No new plan writes | Reject ownership mismatch |
| Two concurrent plan replacements | One CAS/lock winner; no mixed plan/task set | Loser re-reads current generation plan and returns conflict |
| Unique previous_plan_id index conflict | Transaction rolled back | Inspect exact same-generation successor; no arbitrary winner |
| Existing legacy plan_id grouping ambiguous | No inferred migration | Quarantine ambiguous rows; D-07 decision |

## 5. Failure matrix — task completion

| Failure/race | Required persisted state | Safe behavior |
|---|---|---|
| Task not found in exact generation | No writes | Return not found/ownership-safe result |
| Two completion callbacks race | Exactly one state transition open → done | CAS on context + task_id + expected status |
| Task status update succeeds but reminder disable fails | Whole transaction rolled back | Retry; task and reminder remain consistent |
| Task already completed | No duplicate state change | Idempotent success/no-op only if exact operation identity matches |
| Old generation task ID reused in new generation | Old context cannot mutate new task | Composite ownership key required |

## 6. Failure matrix — reschedule and overdue rebalance

| Failure/race | Required persisted state | Safe behavior |
|---|---|---|
| Task due_at changed by another writer | No overwrite | CAS expected due_at/status; return conflict |
| Task manually locked while rebalance runs | Manual lock wins | schedule_locked and row version fence |
| Task update succeeds, reminder update fails | Whole transaction rolled back | Retry same schedule operation |
| Task/reminder update succeeds, schedule event insert fails | Whole transaction rolled back | No schedule change without audit event |
| Two reschedules race | One wins; one conflict | Exact event ID and expected prior due_at |
| Generation closes during reschedule | Close fence serializes; operation rejected or completes before close | Never write after close fence |
| DST/timezone conversion ambiguity | No silent time shift beyond documented policy | Persist canonical UTC instant and timezone policy evidence |

## 7. Failure matrix — carry-forward/archive

| Failure/race | Required persisted state | Safe behavior |
|---|---|---|
| Source archived task is not in context generation | No writes | Reject ownership mismatch |
| Successor already exists | No second successor | Unique scoped supersedes constraint + idempotency key |
| New task inserted, reminder insert fails | Whole transaction rolled back | Retry same carry-forward operation |
| Source task changes state during carry-forward | CAS fails | Re-read; require new explicit action |
| New generation is active while old archive flow resumes | Old context rejected | Do not carry data across generation boundary |
| Supersedes ID collides across generations | Allowed only if final uniqueness scope includes generation and owner | Composite unique key required |

## 8. Worker and Telegram delivery boundary

Although reminders are J5, they are a dependency of task creation and are included here to prevent an incomplete J2 contract.

1. Queue item includes user_id, generation_id, task_id/occurrence_id and stable operation identity.
2. Worker claims exact occurrence with lease/fencing.
3. Before send, revalidate generation ACTIVE, current consent, reminder opt-in and entitlement as required.
4. Send occurs outside DB transaction.
5. On confirmed send, mark delivered/advance exact occurrence.
6. On timeout or ambiguous Telegram response, mark UNKNOWN and reconcile; never blind resend.
7. If generation closes after claim but before send, final fence rejects send.
8. If generation closes after Telegram accepted the message but before local confirmation, reconcile exact occurrence; do not send a duplicate.

D-06/D-10 must be approved before live reminder delivery semantics can be implemented.

## 9. Required test cases (not run)

- Every failure point in sections 2–8 injected after each durable write.
- Concurrent duplicate diagnostic finalization from two independent connections.
- Concurrent task completion, reschedule vs completion, manual lock vs rebalance.
- Duplicate carry-forward with same and different operation IDs.
- Old context used after generation closes/reopens.
- Same user, two generations, identical local task IDs.
- Commit succeeds, Telegram delivery fails; retry returns committed result once.
- SQLite rollback and PostgreSQL independent-connection parity.
- Process restart with unresolved lease/UNKNOWN operation.
- No raw financial data or identifiers in logs.

## 10. Next step — G58

Create the test-case catalog with stable IDs, expected transaction boundary, injection point, expected rows/state, and SQLite/PostgreSQL parity flag. Keep it as source/specification only until runtime test permission.

## 11. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
