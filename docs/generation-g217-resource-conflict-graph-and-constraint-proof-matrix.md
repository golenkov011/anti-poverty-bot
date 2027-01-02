# G217 — Resource conflict graph and constraint proof matrix

**Status:** documentation-only static analysis; no implementation or live database verification  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Inputs:** G202, G215, G216 and the exact source baseline recorded in G216.

## 1. Scope and evidence standard

G217 converts the SQL writer inventory into a resource-conflict matrix. It distinguishes:
- **source-confirmed order:** directly visible in the reviewed SQL/function order;
- **possible conflict:** two paths mutate/read-lock overlapping rows or uniqueness resources, but a cycle depends on timing/driver/constraints;
- **unproven:** required DDL, live schema, caller or runtime evidence is unavailable.

No production PostgreSQL locks, SQLite pragmas, catalog constraints, deadlock logs, process count or deployed worker topology were inspected. Therefore this document does not claim a global lock order is proven.

## 2. Constraint scan

The source DDL scan of `commercial_storage.py` and `storage.py` identified:
- primary-key uniqueness on payment intents, payment locks, payments, subscription chains, confirmations, reviews, payment events, subscriptions, AI requests, AI reconciliation confirmations, AI usage composite key, profiles and progress;
- explicit indexes for subscription-chain lookup, payment-event status, reminder due scans, task schedule history and plan/task supersession;
- partial unique indexes for `action_plan_revisions.previous_plan_id` and `action_tasks.supersedes_task_id`.

The inspected CREATE TABLE/INDEX source fragments did not expose explicit `FOREIGN KEY` or `REFERENCES` clauses. This is a source-scan observation only. It does **not** prove that deployed databases have no foreign keys: prior migrations, manual DDL, or another schema owner may have added constraints. Live catalog inspection is separately gated and was not performed.

### Constraint classes that can create waits

| Class | Source evidence | Conflict relevance |
|---|---|---|
| Primary key | Most domain tables use single-column PK; `ai_usage` uses user+period identity | concurrent insert/upsert on same logical row |
| Unique/partial unique | plan/task supersession indexes; PKs | competing inserts/upserts can wait before one wins |
| Advisory lock | AI reservation uses period-keyed PostgreSQL transaction advisory lock | serializes same period reservation path only |
| Row lock | payment mutex and selected payment/AI rows use `FOR UPDATE` | explicit wait-for edges |
| SQLite writer lock | selected paths use `BEGIN IMMEDIATE` | serializes writers more broadly than PostgreSQL row locks |
| Implicit transaction | `get_db()` yields connections; many functions commit explicitly | lock start/release depends on driver/autocommit configuration |

## 3. Resource identifiers and ownership

| Resource ID | Logical identity | Current owner | Key callers |
|---|---|---|---|
| R-AUTH | future per-user authorization generation | not implemented | future consent, AI, payment, product, reminder, close paths |
| R-LIFE | future G34 lifecycle procedure/step row | protocol/design only | future revoke/delete |
| R-AI-PERIOD | AI period advisory lock | `begin_ai_request` / legacy reserve | AI reservation |
| R-AI-REQ | `ai_requests.request_id` | AI storage | finish, prepare, reconcile, deletion |
| R-AI-CONF | `ai_request_reconciliation_confirmations.request_id` | AI reconciliation | prepare, claim, reconcile, deletion |
| R-AI-USAGE | `ai_usage(user_id,period)` | AI storage | reserve, finish, reconcile, global sums, deletion |
| R-PAY-USER | `payment_user_locks.user_id` | payment storage | payment intent, activation, recovery, cancellation, refund, inbox finalization |
| R-PAY-INTENT | `payment_intents.payload` | payment storage | checkout and payment activation/recovery |
| R-PAYMENT | `payments.charge_id` | payment storage | activation, review, refund, recovery |
| R-SUB | `subscriptions.user_id` and exact charge | payment storage + account deletion | activation, renewal, cancellation, refund, account deletion |
| R-CHAIN | `telegram_subscription_chains.initial_charge_id` | payment storage | activation, renewal, cancel, refund |
| R-REMIND-USER | `user_reminders.user_id` | legacy reminder storage | settings, due/send/advance |
| R-REMIND-TASK | `task_reminders.task_id` | legacy reminder storage | task schedule and worker |
| R-TASK | `action_tasks.task_id` | product/task storage | task completion, rebalance, reschedule, reminder |
| R-PRODUCT | future immutable user/generation context | Protocol only | product UoW |
| R-EXT | future ExternalOperation identity/operation row | Protocol only | external-effect coordinator |
| R-AUDIT | future append-only audit/outbox | not wired | lifecycle/ExternalOperation |

## 4. Conflict matrix

Legend:
- **S** — source-confirmed overlapping resource/ordering.
- **P** — plausible concurrent conflict; exact cycle depends on driver, constraints or timing.
- **M** — missing common serialization primitive.
- **U** — not enough concrete adapter/schema evidence to classify.
- A blank cell means no conflict identified in this bounded review, not proof of no conflict.

| Path A | Path B | Shared resource(s) | Class | Result / required treatment |
|---|---|---|---|---|
| AI finish | AI reconcile | R-AI-REQ, R-AI-USAGE | S | Both PostgreSQL paths use request before usage; compatible local order |
| AI reconcile | AI prepare | R-AI-REQ, R-AI-CONF | S | Both request before confirmation in PostgreSQL; compatible order |
| AI finish | privacy revoke/delete | R-AI-REQ, R-AI-USAGE | P | Deletion removes usage then requests after confirmation cleanup; possible reverse wait |
| AI reconcile | privacy revoke/delete | R-AI-REQ, R-AI-CONF, R-AI-USAGE | P | Same deletion order mismatch; deletion can also erase unresolved evidence |
| AI reserve | AI finish/reconcile | R-AI-USAGE, R-AI-REQ, R-AI-PERIOD | P | Reservation uses period advisory lock then usage; finish uses request then usage; no proven reverse row edge, but aggregate and advisory interactions need two-session proof |
| AI consent revoke | AI reserve/dispatch | consent + R-AUTH missing | M | No common fence; check-to-dispatch race |
| AI settlement | AI answer delivery | request state / delivery state absent | M | Settlement may complete while Telegram delivery fails; no durable delivery occurrence |
| Payment activation | payment cancellation/refund | R-PAY-USER, R-SUB, R-CHAIN | S | Common payment mutex is positive local serialization, exact sub-order still needs proof |
| Payment activation/recovery | account deletion | R-SUB, R-PAY-USER | M/P | Deletion updates subscription without payment mutex; race possible |
| Payment inbox finalization | payment activation | R-PAY-USER, payment/intent/subscription | S | Inbox finalizer re-reads exact evidence after acquiring same payment mutex; validate all call paths |
| Refund state transition | subscription cancellation | R-PAY-USER, R-PAYMENT, R-SUB, R-CHAIN | P | Common mutex serializes local mutations; external Telegram side effects remain a multi-phase saga |
| Reminder settings | reminder worker | R-REMIND-USER | P/M | Legacy settings and worker not protected by a durable occurrence lease/fence |
| Task reschedule/complete | reminder worker | R-TASK, R-REMIND-TASK | P | Concurrent task/reminder mutation; exact locking/conditional update coverage incomplete |
| Product write | G34 close | R-PRODUCT, R-LIFE absent | U/M | Protocol promises context validation, but no concrete shared runtime adapter |
| ExternalOperation claim | G34 close/payment | R-EXT, R-LIFE, R-AUTH absent | U/M | Contracts exist; no concrete persistence/atomic handoff |
| Diagnostic save/progress | account deletion | profile/progress rows, R-AUTH absent | M | Direct writers have no shared close fence |
| Reminder worker | polling handler | reminder rows and consent/subscription | M | Independent asyncio task; polling serialization does not serialize worker |

## 5. Confirmed and possible cycle analysis

### 5.1 AI request/usage deletion cycle

**Observed source order:**
- Finish: lock `ai_requests` row, then update `ai_usage`.
- PostgreSQL reconcile: lock request, then confirmation, then usage.
- Privacy revoke/account delete: delete confirmation rows, then delete `ai_usage`, then delete `ai_requests`.

**Possible interleaving:**
1. T1 locks one AI request and waits for its usage row.
2. T2 deletes/locks the usage row and later waits to delete the same AI request.
3. PostgreSQL detects a cycle if both transactions hold the respective conflicting row locks.

This is a plausible deadlock, not a live-observed one. Actual outcome depends on exact statements, indexes, constraints and driver transaction semantics. The correct target is a single shared order plus durable evidence handoff; do not simply reorder deletes and erase a potentially billable operation.

### 5.2 Payment activation/account-close race

**Observed source order:**
- Payment mutation acquires `payment_user_locks` before updating subscription/chain state.
- Account deletion updates subscriptions without acquiring that lock.

This is a missing serialization edge, not yet a proven deadlock cycle. It can produce an interleaving where account deletion and payment activation/recovery both commit based on different snapshots/order. Target: authorization fence first, then payment mutex, with a policy for paid events that arrive after close has won.

### 5.3 Reminder send/revoke race

The worker reads reminder and consent/subscription state, then sends Telegram outside a transaction and advances the schedule later. Revoke/close can commit between check and send. This is a race/authorization gap, not necessarily a DB deadlock. Target: durable occurrence lease, fence generation, send outside transaction, then confirmed/UNKNOWN receipt.

### 5.4 AI period advisory lock and row locks

`begin_ai_request()` takes a transaction-scoped advisory lock keyed by period and then reads/writes aggregate usage. Finish/reconcile do not acquire that advisory lock; they lock request/usage rows. No reverse advisory-lock acquisition was found in the bounded paths, so G217 does not assert an advisory/row-lock cycle. However:
- all writers to global period totals must participate in one coherent budget ledger protocol;
- advisory lock key collision characteristics and every caller must be inventoried;
- two-session tests must cover reserve versus settlement/reconciliation and global budget limits.

## 6. Transaction pair acceptance matrix

These are future test cases, not tests that have been authored or run.

| ID | Concurrent paths | Required result |
|---|---|---|
| G217-T01 | AI finish vs AI reconcile, same request | Exactly one terminal transition; usage reserve removed once |
| G217-T02 | AI finish vs privacy revoke | No deadlock; revoke cannot erase unresolved billable evidence |
| G217-T03 | AI reconcile vs account deletion | No deadlock; evidence handoff before user-data cleanup |
| G217-T04 | AI reserve vs AI reserve, same period/user | Global and per-user limits not exceeded; one request identity per invocation |
| G217-T05 | AI reserve vs global budget settlement | Global reserve/actual totals remain correct under concurrency |
| G217-T06 | Payment activation vs account deletion | Fence winner deterministic; no post-close entitlement grant |
| G217-T07 | Payment renewal recovery vs account deletion | Same deterministic close/payment policy |
| G217-T08 | Payment activation vs cancellation/refund | Payment mutex prevents contradictory local state |
| G217-T09 | Telegram payment event finalization vs close | Delayed paid event becomes evidence/review if close won |
| G217-T10 | Reminder claim vs reminder disable | Disabled occurrence cannot newly authorize send |
| G217-T11 | Reminder send vs privacy revoke | Revoke before authorization prevents send; in-flight result becomes durable/UNKNOWN |
| G217-T12 | Task reschedule vs reminder claim | One exact due occurrence is claimed; no stale schedule advance |
| G217-T13 | Product write vs account close | Close fence rejects stale product context |
| G217-T14 | ExternalOperation claim vs close | Close and provider operation have deterministic durable handoff |
| G217-T15 | Two workers claim same ExternalOperation | One lease/fence wins; stale owner cannot finalize |
| G217-T16 | Two bot processes reserve/close/send same user | Database, not in-memory FSM, enforces global correctness |

## 7. Required proof artifacts before a global lock-order freeze

1. **Complete caller inventory:** every write function and all callers, including tests, admin commands, background workers and scheduled tasks.
2. **Full SQL inventory:** statements, predicates, update order, conditional rowcounts, transaction start/commit/rollback.
3. **Schema constraints:** exact deployed PK/FK/unique/check constraints and indexes; source DDL is not a substitute for live catalog inspection.
4. **Driver configuration:** SQLite journal mode, FK pragma, busy timeout, autocommit/transaction settings; PostgreSQL isolation level and connection-pool behavior.
5. **Runtime topology:** number of bot processes, workers and scheduled instances; in-memory FSM is process-local.
6. **Wait-for proof:** for every pair of concurrently executable transactions, show no reverse lock edge or document the serialized boundary.
7. **Failure injection:** crash/timeout after every durable phase, especially after invocation markers and external sends.
8. **Evidence retention:** legally approved minimum records needed to reconcile provider costs and payment side effects after deletion.

## 8. Proposed implementation order after proof closure

1. Close the full caller/SQL/constraint inventory.
2. Decide the concrete UserAuthorizationFence persistence location and version semantics.
3. Prove a lock hierarchy that reconciles G34 close with Payment UoW restrictions.
4. Implement a concrete TransactionManager and SQLite/PostgreSQL adapters in a separately approved scope.
5. Fix AI settlement/revoke/delete ordering and preserve unresolved evidence.
6. Integrate payment close fencing and delayed payment review.
7. Add AI invocation marker and separate answer delivery.
8. Integrate reminder occurrence leases and UNKNOWN recovery.
9. Wire Product/G34/ExternalOperation adapters.
10. Run SQLite/PostgreSQL concurrency, crash and parity tests only after test and DB scopes are explicitly approved.

## 9. Open decisions and boundaries

- O203-06 detailed quota semantics remain unresolved. No rolling 30-day quota, reservation refund behavior or delivery-failure quota policy is approved.
- G34-O1..O5, D-01/D-02/D-04/D-05/D-08/D-09/D-10 and O-113-01..10 remain open.
- AI payload/consent wording, provider billing evidence and delivery payload retention remain open.
- G203 lock hierarchy remains a candidate; G217 does not upgrade it to proven or approved runtime order.

No source, test, schema, migration, DB/Neon, compile, GitHub Actions, Telegram/provider API, production, deployment, merge or PR workflow changes were made. No tests were run. This document grants no implementation permission.
