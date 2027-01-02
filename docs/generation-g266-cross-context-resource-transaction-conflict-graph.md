# G266 — Cross-Context Resource, Transaction and Conflict Graph

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Reviewed commit: 73fc28af450f3280b1deb7a577a9095385068b68
Type: documentation-only static concurrency analysis; no implementation authorization.

## 1. Purpose

G266 consolidates the resource and transaction evidence from G202, G215–G218, G242, G245, G258–G265 and the exact source baseline at the reviewed commit. It distinguishes source-confirmed local order from candidate cross-context order and unproven behavior. It does not claim that a global lock order has been proven.

## 2. Source baseline

The branch HEAD at review time was 73fc28af450f3280b1deb7a577a9095385068b68. Relevant source fingerprints:
- commercial_storage.py — 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17
- storage.py — c09a051b452123071991cea517d53b124185d91b
- commercial.py — 7b5fdc0f84917926f5acb73321ba3a35fba60907
- bot.py — e1e035661546697cdfb589c70104fbf21d64ebe9
- main.py — 64856fc238d3542f00304d78e63886ea6d90741c
- ai_assistant.py — 09dde00bc9ecdabc917d8b17958996670fce72e0
- transaction_uow.py — 17bc1a32b33e597d9d50897866a68a82e83bed50
- external_operation_repository.py — 867adee80fe546f68f925e91ed4a977c47937eb0
- external_operation_coordinator.py — faa62ff875b5e3e972dd9346408c81e161e06ba3
- generation_repository.py — 65d1228e717fc8f022f6c6a636aa6e601a45f9fc
- product_repository.py — e920f15e05565db017fa421f4a31a6594662b4b2
- reminder_repository.py — f32e4bdf562262ff705390bd94c5e53ce21717ab

## 3. Resource catalogue

| Resource | Current owner/path | Source-confirmed behavior | Cross-context status |
|---|---|---|---|
| R-AUTH: UserAuthorizationFence | No concrete runtime table/adapter identified in reviewed root source | O246 architecture approved; no implementation found | Target first serialization point; currently absent in runtime |
| R-LIFE: G34 lifecycle/step/ledger | generation_models.py and generation_repository.py contracts | Repository is Protocol; no concrete runtime adapter | No shared transaction with domain operations |
| R-PAY-USER: payment_user_locks | commercial_storage.py payment mutations | Insert-if-absent then SELECT; PostgreSQL adds FOR UPDATE | Local payment serialization confirmed; close/delete does not acquire it |
| R-PAY: payments/intents/subscriptions/chains | commercial_storage.py | Mutations run in storage-owned transactions, commonly after payment user lock | No common authorization fence or ExternalOperation adapter |
| R-AI-PERIOD: monthly reservation serialization | begin_ai_request() | PostgreSQL pg_advisory_xact_lock keyed by period; SQLite BEGIN IMMEDIATE | Source-confirmed per-period reservation serialization; cross-context proof absent |
| R-AI-REQ: ai_requests | begin/finish/reconcile | PostgreSQL row lock in finish and reconciliation | AI request-local order confirmed |
| R-AI-CONF: reconciliation confirmations | prepare/reconcile | PostgreSQL confirmation row lock after request row in reconcile | AI request → confirmation order confirmed in reviewed reconciliation path |
| R-AI-USAGE: ai_usage | begin/finish/reconcile | Usage read/update occurs within reservation or request settlement transaction | Potential conflict with deletion order remains |
| R-TASK: action_tasks/action_plan_revisions | finalize_diagnostic/add_plan_tasks/task writers | Several local multi-row mutations share a transaction | No shared fence with revoke/close/reminder send |
| R-REM-PARENT: user_reminders | settings and ordinary reminder writer | Setting/advance operations each own storage transaction | No atomic relationship with final Telegram send |
| R-REM-TASK: task_reminders | task writer/reminder worker | Task/reminder mutations often share local transaction; worker advances separately | No occurrence claim/revision CAS in runtime |
| R-EXT: ExternalOperation and aliases | external_operation contracts | Repository/coordinator Protocol and methods exist | No concrete persistence adapter/runtime dispatcher identified |
| R-UNIQUE: unique-index conflict resources | source DDL, e.g. action_tasks supersedes index | Database uniqueness may serialize conflicting inserts | Live schema/index application and two-session behavior unverified |

## 4. Source-confirmed local transaction sequences

### 4.1 Payment

Payment activation, subscription cancellation and auto-renew synchronization acquire `payment_user_locks` before touching payment/subscription/chain rows. PostgreSQL uses `FOR UPDATE` on that user lock row. This is a source-confirmed local payment order, not a global order.

`delete_account_data()` updates subscriptions and deletes user-owned rows in one storage transaction but does not acquire `payment_user_locks`. This creates an unclosed race with payment activation/recovery/cancellation paths. The current account-deletion handler also performs Telegram cancellation and local synchronization before calling data deletion; these are separate durable phases without a G34 operation ledger.

### 4.2 AI

- `begin_ai_request()`: PostgreSQL advisory transaction lock for the monthly period; aggregates quota/budget; reserves usage; inserts ai_requests; commits once.
- `_finish_ai_request()`: PostgreSQL locks ai_requests then updates ai_usage; commits once.
- `prepare_ai_request_reconciliation()`: locks ai_requests before reading/upserting confirmation state.
- `reconcile_ai_request()`: PostgreSQL locks ai_requests → reconciliation confirmation → ai_usage.
- `revoke_privacy_consent()` and `delete_account_data()`: delete confirmation rows, then delete ai_usage and ai_requests through their table loops.

The finish/reconcile path and deletion path do not share a proved global row-lock order. A possible wait cycle remains when one transaction holds an AI request row and waits for usage while a deletion transaction holds/changes usage and then waits on request-related constraints or rows. This is a static risk; no live deadlock has been observed. The safe fix is not merely reordering DELETE statements: in-flight evidence and the authorization fence must be handled first.

### 4.3 Product/task/reminder

The product/task writers have useful local atomic units: diagnostic finalization, plan rebuild, task completion plus reminder disable, task reschedule plus schedule event/reminder timing, and carry-forward successor plus task reminder insertion. Preserve these units during migration.

The reminder worker separately reads due rows, checks eligibility, sends Telegram and advances schedule. The final eligibility read and provider call are not serialized with task completion, reschedule, opt-out, consent revoke or account close. Schedule advancement does not carry an expected occurrence/revision CAS in the reviewed legacy runtime.

### 4.4 Generic ExternalOperation and transaction manager

`TransactionManager` exposes payment and read-only readiness UoWs as Protocol methods. ExternalOperation repository/coordinator methods accept a transaction manager, but no concrete shared transaction adapter was identified in the reviewed runtime. Product, generation and reminder repositories are likewise Protocol contracts. No runtime-wide UoW currently composes R-AUTH, G34 and domain resources.

## 5. Wait-for/conflict graph

Legend: **S** = source-confirmed local sequence; **C** = candidate target order; **U** = unproven edge or runtime behavior.

| Edge / interaction | Status | Risk |
|---|---|---|
| payment_user_locks → payment/subscription/chain rows | S | Local order is clear; external fence integration absent |
| AI request → confirmation → usage during reconcile | S | Local order is clear for this path |
| AI request → usage during settlement | S | Must remain compatible with reconciliation order |
| deletion confirmation/usage/request cleanup vs AI settlement/reconcile | U | Potential PostgreSQL lock inversion / evidence deletion race |
| account deletion subscription update vs payment_user_locks | U | Payment mutation may race close/delete |
| consent/revoke vs AI provider invocation/delivery | U | No durable shared authorization barrier |
| reminder due check vs Telegram send vs task mutation/opt-out | U | Stale or unauthorized send; ambiguous provider result |
| two reminder workers vs same occurrence | U | No durable canonical occurrence claim in runtime |
| stale reminder advancement vs reschedule/revision | U | Old worker may overwrite newer schedule |
| UserAuthorizationFence → G34 lifecycle → one domain resource → local rows → audit/outbox | C | Architecture candidate only; complete reverse-edge proof absent |
| ExternalOperation RUNNING marker and authorization in one UoW | C | O246-04 approved, adapter/runtime composition absent |

## 6. Candidate target order — not yet proven

The only acceptable target direction consistent with O246 is:
1. Lock/CAS the per-user UserAuthorizationFence as the first serialization point.
2. Lock the G34 lifecycle row only when the operation participates in a close/revoke procedure.
3. Acquire exactly one domain serialization resource for the operation (payment mutex, AI request/period resource, product/task resource, or reminder occurrence lease).
4. Lock/update domain rows in their proven local order.
5. Write ExternalOperation transition/audit/outbox in the same transaction when it represents the same authorization/provider boundary.
6. Commit; only then perform Telegram/provider network I/O.

This is a candidate composition contract, not a final global order. In particular, payment UoW restrictions, G34 handoff and AI period advisory locking still need a full resource graph and two-session proof. No transaction may call a legacy helper that opens/commits another connection.

## 7. Mandatory proof obligations before implementation

- P266-01: complete AST caller manifest on exact branch checkout; classify indirect/dynamic calls.
- P266-02: enumerate all SQL row locks, advisory locks, unique constraints/indexes, FK checks and transaction boundaries.
- P266-03: prove AI settlement/reconciliation/deletion order with PostgreSQL two-session tests and rollback cases.
- P266-04: prove payment mutation vs close/delete serialization using the same fence and payment mutex.
- P266-05: prove consent/revoke vs AI invocation marker and answer suppression.
- P266-06: prove reminder occurrence claim, task revision CAS, revoke/opt-out precedence and UNKNOWN recovery.
- P266-07: prove ExternalOperation and G34 step finalization can share one connection/transaction without nested UoWs.
- P266-08: prove SQLite semantics and rollback parity.
- P266-09: verify live test-branch schema/indexes only under separate DB approval.
- P266-10: prove actual deployment topology and single canonical dispatcher before enabling reminder delivery.

## 8. Current readiness conclusion

The source proves several domain-local transaction sequences, but not a safe cross-context order. The shared UserAuthorizationFence, G34 lifecycle persistence, concrete transaction manager, persistent ExternalOperation adapter and durable reminder dispatcher are not yet runtime-integrated. Therefore no claim of global concurrency safety or commercial production readiness is supported.

## 9. Permission boundary and non-actions

G266 is documentation-only:
- no source or test files changed or authored;
- no AST validator, compile or tests executed;
- no manifest/G54/G132 regeneration;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API calls;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

G34-O1..O5, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, O-113-01..10, R241-D01..D07 and detailed O203-06 remain open. No new implementation permission is created by this document.
