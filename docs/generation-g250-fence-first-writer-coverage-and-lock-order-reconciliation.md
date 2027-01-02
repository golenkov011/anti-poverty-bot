# G250 — Fence-First Writer Coverage and Lock-Order Reconciliation

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only static architecture reconciliation.

## 1. Purpose

G250 reconciles the owner-approved O246 fence-first architecture with the existing resource/writer evidence in G175, G180, G202, G215, G216, G217, G219, G220, G242 and G248.

It identifies which existing workflows must participate in UserAuthorizationFence, which are read-only, and where the current source lock order conflicts with the approved target. It does not claim that a global lock order has been proven.

## 2. Approved target order and transaction rules

The architecture baseline is now:
1. UserAuthorizationFence — first serialization point for user-scoped authorizing/mutating work.
2. G34 lifecycle/close row only when the operation participates in close/revoke or requires lifecycle validation.
3. One domain serialization resource — payment mutex, AI request/usage resource, product/task context, reminder occurrence or canonical ExternalOperation lease.
4. Domain rows in their proven local order.
5. Audit/outbox writes.

Rules:
- No transaction may acquire UserAuthorizationFence after a domain lock.
- No network I/O while DB locks/transaction are held.
- The ExternalOperation RUNNING marker and final authorization validation must commit together.
- Existing legacy functions that open/commit their own get_db() transaction cannot be nested inside a composed UoW.
- Payment UoW remains payment-scoped; it must gain explicit fence-first composition without silently acquiring a G34/product-generation lock.
- The order above is a target hierarchy, not a proven current global order.

## 3. Writer coverage matrix

| Workflow / source entry | Current storage/domain resources | Fence participation required? | Current gap / conflict |
|---|---|---|---|
| /ask AI request reservation | AI period advisory lock (PostgreSQL) / SQLite BEGIN IMMEDIATE; ai_usage; ai_requests | YES before consent/entitlement authorization and reservation | No shared durable fence. Reservation and provider invocation marker are separate concerns. |
| AI provider invocation marker (not currently durable) | ai_requests plus minimal usage/evidence | YES; atomic with current authorization version | No invocation marker in current source. |
| AI settlement/reconciliation | ai_requests → confirmations → ai_usage | YES for authorization-sensitive completion/close handoff; preserve potentially billable evidence | G181 fixes one local order, but deletion path may still invert request/usage. |
| AI-only consent revoke | AI consent row deletion | YES; increment fence and block future dispatch atomically | Current /ai_revoke deletes consent only; in-flight /ask can still send answer. |
| Full privacy revoke | user consent, AI rows, diagnostic/task/reminder data | YES; fence first, then lifecycle/consent/data cleanup | Current revoke deletes AI confirmations/usage/requests before/with other rows; no common fence. Must not cancel auto-renew implicitly. |
| Account deletion / G34 close | subscription, Telegram auto-renew effect, profile/task/reminder/AI cleanup | YES; fence/close transition first | Current sequential Telegram cancel → local sync → delete data is not a durable G34 close saga; payment mutex missing in delete_account_data. |
| Payment checkout/invoice creation | payment_user_locks, payment_intents, provider invoice call | YES before authorization-sensitive checkout claim and invocation marker | Current payment mutex exists, but no universal fence. Invoice creation uncertain outcome remains a separate operation design issue. |
| Pre-checkout validation | intent/payment identity reads and validation | YES for close/authorization race; may be read-only under fence snapshot | Must not grant entitlement; exact semantics require source contract. |
| successful_payment / delayed payment | payment event inbox, payment, intent, subscription, chain | YES; if close fence wins, paid event is evidence/review, not automatic new entitlement | Current payment serialization uses payment_user_locks; account delete does not use it. O203-02 approved precedence architecture but adapter not implemented. |
| Subscription auto-renew cancellation | payment_user_locks, subscription/chain, ExternalOperation; Telegram API | YES before durable invocation marker | Current local payment lock exists, but no shared user fence or unified operation adapter. |
| Refund saga | subscription cancellation + refund operations, payment evidence | YES; one fence before the workflow and one canonical operation per distinct provider effect | G148 Option A approved. Refund and cancellation remain two ExternalOperations correlated by workflow_id; no implementation permission. |
| Reminder settings opt-in/opt-out | user_reminders | YES; opt-out increments fence/invalidates not-yet-started occurrences | Current setting changes do not share send authorization fence. |
| Daily reminder worker | user_reminders, ExternalOperation, occurrence lease | YES immediately before RUNNING | Legacy worker does due-read/check/send/advance; no durable occurrence claim/UNKNOWN. |
| Task reminder worker | task_reminders, action_tasks, user_reminders | YES; also exact task/schedule revision | Worker can race with completion/reschedule/archive/close; no durable CAS or receipt. |
| Task complete/reschedule/carry-forward | action_tasks, task_reminders, task_schedule_events | YES where it invalidates a due occurrence or changes user-owned plan state | Current functions own independent transactions; worker send is not serialized with these mutations. |
| Diagnostic finalization / plan replacement | profiles, progress, snapshots, action_tasks, task_reminders, plan revisions | YES; generation/lifecycle context must be checked | Current finalize_diagnostic owns transaction but has no common fence. |
| Plan rebuild / add_plan_tasks | action_tasks, reminders, plan revision | YES | Legacy storage transaction; no common fence with task reminder worker. |
| /done, reschedule, rebalance, carry forward | task rows and reminder schedule | YES | Same-user stale worker can send or advance after task state changed. |
| Read-only /progress, /calendar, /task_history, /expenses_view | SELECT-only domain reads | Normally NO mutation fence; must honor consent/access policy and use a consistent snapshot where required | Do not serialize all harmless reads behind the write fence without a demonstrated need. |
| /last_result | profile/snapshot reads | NO write fence; current privacy consent still required | Read-only access gate is not a reason to mutate fence. |
| Admin read-only payment/subscription audits | payment/chain/event SELECT | NO mutation fence; privileged authorization still required | Keep read-only capability separate from payment mutation capability. |
| Readiness/probe queries | schema/readiness metadata | NO user fence | Must remain genuinely read-only. |

This matrix is a target coverage classification. Exact handler and storage callsites must be refreshed against current branch fingerprints before any implementation.

## 4. Existing lock orders and conflicts

### 4.1 Payment

Source-confirmed current local pattern:
- payment_user_locks;
- payment/intent/subscription/chain rows;
- local commit;
- Telegram calls outside the storage transaction in the reviewed handlers.

Conflict:
- approved UserAuthorizationFence must precede payment_user_locks.
- delete_account_data() currently updates subscription rows without acquiring payment_user_locks.
- A future Payment UoW must expose a fence-first composition while preserving its payment-only domain capability. It must not secretly acquire G34/product generation locks.

### 4.2 AI

Source-confirmed local paths:
- _finish_ai_request(): ai_requests → ai_usage;
- prepare_ai_request_reconciliation(): ai_requests → reconciliation confirmation;
- reconcile_ai_request() after G181: ai_requests → confirmation → ai_usage;
- privacy revoke/account deletion remove confirmation/usage/request rows in their existing deletion sequence;
- begin_ai_request() uses a period-level advisory transaction lock in PostgreSQL and a SQLite write transaction.

Conflict:
- existing request/usage ordering must be preserved while UserAuthorizationFence is acquired first.
- deletion cannot simply reorder a few DELETE statements and assume the in-flight provider operation is safe; it must preserve minimal potentially billable evidence and serialize authorization/close.
- no global AI/deletion concurrency proof exists.

### 4.3 Product/task/reminder

Source-confirmed local paths:
- task complete updates task and disables reminder in one storage transaction;
- reschedule updates task due time, schedule event and reminder timing in one transaction;
- rebalance updates due date/reminder timing/schedule event in caller transaction;
- carry-forward inserts successor and reminder in one transaction;
- diagnostic finalization and plan rebuild update task/reminder rows transactionally.

Conflict:
- reminder worker is a separate asyncio task and performs due read, consent/subscription check, Telegram send and schedule advance across multiple transactions.
- no common fence or durable occurrence claim prevents a stale worker from sending after a task mutation or opt-out.
- task schedule revision CAS is missing from the active worker path.

### 4.4 ExternalOperation / G34

Source-confirmed:
- generic ExternalOperation model/Protocol exists;
- scoped OPERATIONAL operations require generation context and lock_product_context;
- no concrete SQLite/PostgreSQL adapters or reminder-capable operational TransactionManager are wired into the runtime.

Conflict:
- approved UserAuthorizationFence must be acquired before generation context and ExternalOperation.
- G34 remains a separate lifecycle state machine and its owner decisions remain open.
- O246 approval does not grant a hidden generation lock to Payment UoW.

## 5. Read-only classification

Do not acquire a write fence for every read by default. Separate:
- pure read-only query capability (progress, calendar, task history, payment audit, readiness);
- authorization-sensitive read that must check current consent/subscription but need not mutate;
- write/dispatch authorization that must acquire the fence and bind a version to the subsequent durable operation.

A read performed before the fence cannot be reused as dispatch authorization after the fence may have changed. The dispatch transaction must revalidate.

## 6. Lock-order proof obligations

The following must be demonstrated before claiming a global order:

- G250-P01: complete all writer paths, including tests/scripts/migrations and indirect wrappers.
- G250-P02: prove every user-scoped mutating/dispatching path acquires UserAuthorizationFence first.
- G250-P03: prove no caller acquires fence after payment_user_locks, AI request/usage locks, generation row, task row or reminder occurrence lease.
- G250-P04: prove AI request → confirmation → usage remains consistent with every revoke/delete path.
- G250-P05: prove payment fence → payment_user_locks → payment/intent/subscription/chain order, including account close.
- G250-P06: prove G34 close and ExternalOperation transitions share a safe order without nested UoW.
- G250-P07: prove reminder fence → occurrence/ExternalOperation lease → schedule/task rows; no second lease ownership.
- G250-P08: prove product/task writes cannot invalidate an occurrence after the final authorization transaction without revision CAS rejecting stale finalization.
- G250-P09: prove SQLite and PostgreSQL observable behavior parity.
- G250-P10: execute two-session PostgreSQL deadlock/race tests after explicit DB/test approval.
- G250-P11: verify actual runtime process/worker topology and distributed claim behavior.
- G250-P12: prove no network I/O occurs while a database transaction is open.

## 7. Current status

- O246-01..05: APPROVED.
- G148 Option A and O150-01..08: APPROVED.
- O203-01..06: APPROVED at architecture level; detailed quota semantics remain open.
- G34-O1..O5: OPEN.
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10: OPEN.
- O-113-01..10: OPEN.
- R241 reminder product/operations decisions: OPEN.
- Global lock order: NOT PROVEN.
- Concrete fence/operational UoW/ExternalOperation/reminder adapters: NOT IMPLEMENTED in reviewed runtime.
- Legacy reminder worker replacement: NOT IMPLEMENTED.

## 8. Next safe step

G251 should freeze the exact pure interface delta for UserAuthorizationFence, ReminderOccurrence schedule revision and the operational UoW capability, naming every method and invariant. It must remain a source-free specification until separately approved. G34 and legal decisions continue as independent gates.

## 9. Non-actions

G250 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.
