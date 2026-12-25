# G255 — Lock-Order Proof Obligation Closure Ledger

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only proof-status ledger.

## 1. Purpose

G255 consolidates G215, G217, G242 and G250. It distinguishes source-confirmed local order, approved target order, missing adapter evidence and concurrency behavior that cannot be established by static reading. It does not claim global lock-order closure.

## 2. Evidence basis

Previously reviewed source baseline:
- commercial_storage.py: 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17
- commercial.py: 7b5fdc0f84917926f5acb73321ba3a35fba60907
- storage.py: c09a051b452123071991cea517d53b124185d91b
- bot.py: e1e035661546697cdfb589c70104fbf21d64ebe9
- main.py: 64856fc238d3542f00304d78e63886ea6d90741c
- external_operation_repository.py: 867adee80fe546f68f925e91ed4a977c47937eb0
- external_operation_coordinator.py: faa62ff875b5e3e972dd9346408c81e161e06ba3
- transaction_uow.py: 17bc1a32b33e597d9d50897866a68a82e83bed50
- generation_repository.py: 65d1228e717fc8f022f6c6a636aa6e601a45f9fc
- product_repository.py: e920f15e05565db017fa421f4a31a6594662b4b2
- reminder_repository.py: f32e4bdf562262ff705390bd94c5e53ce21717ab

This is a historical static-review baseline. Re-fetch exact blobs before future implementation. No live database catalog, lock logs or deployment replica count was inspected.

## 3. Approved target order

O246-01..05 approved:
1. UserAuthorizationFence first.
2. G34 lifecycle context only where applicable.
3. One domain serialization resource / canonical ExternalOperation lease.
4. Domain rows in proven local order.
5. Audit/outbox.
6. Commit before any Telegram/provider call.

Payment UoW remains payment-scoped and cannot hide a generation/product lock. A global order is accepted only after every writer and concurrent wait edge is proven.

## 4. Proof ledger

| ID | Resource path / interaction | Current evidence | Status | Closure evidence required |
|---|---|---|---|---|
| P255-01 | UserAuthorizationFence → all user-scoped writers | O246 approved; no exact fence symbol in 24 root Python files scanned by G243 | OPEN / NOT IMPLEMENTED | Concrete fence adapter and exhaustive writer proof |
| P255-02 | AI finish: ai_requests → ai_usage | Static source order confirmed | LOCAL ORDER CONFIRMED; GLOBAL OPEN | Fence-first UoW and two-session test |
| P255-03 | AI reconcile: ai_requests → confirmations → ai_usage | G181 source change and G197/G198 static review | LOCAL ORDER CONFIRMED; GLOBAL OPEN | Test execution and concurrency proof |
| P255-04 | Privacy revoke/delete vs AI settlement/reconcile | G202/G215 identify possible reverse wait cycle; no live deadlock observed | OPEN / HIGH | Fence integration, preserve in-flight evidence, PostgreSQL two-session proof |
| P255-05 | AI period advisory lock vs other AI rows | PostgreSQL advisory xact lock; SQLite BEGIN IMMEDIATE | PARTIAL | Prove order relative to fence and all AI paths |
| P255-06 | Payment mutation: payment_user_locks → payment/intent/subscription/chain | Local pattern source-confirmed | LOCAL ORDER CONFIRMED; GLOBAL OPEN | Fence-first Payment UoW and full caller proof |
| P255-07 | Account deletion vs payment mutation | delete_account_data updates subscriptions without payment_user_locks in reviewed source | OPEN / HIGH | Fence-first close flow and payment mutex composition; race test |
| P255-08 | Delayed successful_payment after close | O203-02 precedence approved; no adapter implementation | OPEN / HIGH | Durable fence and evidence/review transition; race test |
| P255-09 | Subscription cancellation/refund vs close | Payment operation design exists; no generic ExternalOperation adapter | OPEN | One canonical operation per effect; close handoff and reconciliation tests |
| P255-10 | Reminder worker vs opt-out/revoke/expiry | Separate asyncio task; check and send not atomic | OPEN / HIGH | Fence-first RUNNING transaction and race tests |
| P255-11 | Reminder worker vs task completion/reschedule/archive | Separate transactions; no schedule revision CAS in worker | OPEN / HIGH | Occurrence revision CAS and race tests |
| P255-12 | Two reminder workers / multiple processes | No durable DB occurrence claim or proven distributed singleton | OPEN / HIGH | Runtime topology proof and two-session claim test |
| P255-13 | OPERATIONAL ExternalOperation vs fence | Scoped operation locks product context; UoW has no fence method | OPEN / BLOCKING | Fence-first operational capability and adapter proof |
| P255-14 | G34 close vs ExternalOperation | Protocol-level design only; G34 owner decisions open | OPEN / BLOCKING | Approved G34 procedure and shared durable handoff |
| P255-15 | Product/task writers vs close/revoke | Legacy helpers own independent transactions; no common fence | OPEN | Fence-first writer migration and close race tests |
| P255-16 | SQLite vs PostgreSQL parity | No complete fence/ExternalOperation adapters | OPEN | Same acceptance matrix on both backends |
| P255-17 | No network I/O inside transaction | Existing handlers generally call Telegram outside storage helper transactions | PARTIAL | Static callgraph and failure tests around every provider call |
| P255-18 | Audit/outbox order and retention | Generic operation audit contract exists; G34/O-113 unresolved | OPEN | Legal policy, atomic write and deletion/replay contract |
| P255-19 | Runtime worker topology | main.py starts reminder worker separately; production replica count not checked | PARTIAL | Verify actual process/replica count and single dispatcher ownership |
| P255-20 | Read-only readiness isolation | Readiness Protocol is read-only by design; adapter not wired | PARTIAL | Concrete read-only adapter and negative mutation tests |

## 5. Wait-for graph summary

Current source paths:
- AI finish: request row → usage row.
- AI reconcile: request row → confirmation row → usage row.
- Revoke/delete removes confirmation, usage and request rows in a different sequence; possible cycle with AI settlement/reconciliation.
- Payment mutation: payment user mutex → payment/intent/subscription/chain rows.
- Account delete: subscription rows may be updated without payment user mutex.
- Reminder worker: due read → consent/subscription checks → Telegram send → schedule advance; no durable shared lease/fence.
- Task mutation: task/reminder rows committed independently of reminder send.
- Scoped OPERATIONAL ExternalOperation: generation/product context lock; no preceding user authorization fence in current capability.

This graph shows source-level potential conflicts, not observed live deadlocks.

Target graph after approved architecture:
- UserAuthorizationFence first for every relevant user-scoped writer/dispatch.
- Optional G34 lifecycle lock next.
- One domain resource / canonical ExternalOperation lease next.
- Local domain rows in one proven order.
- Audit/outbox last.
- Provider network call after commit.

The target graph is not implemented and must not be used to claim current runtime safety.

## 6. Required proof method

Static closure:
1. Inventory source, test, migration and script writers.
2. Map every SQL statement and explicit/advisory lock.
3. Map transaction boundaries and nested helper behavior.
4. Map provider calls and whether they occur inside transactions.
5. Map every pair of writers sharing resources.
6. Derive wait-for edges and show no cycle under the target order.

Runtime closure, only after separate permission:
1. Verify isolated PostgreSQL database identity and role.
2. Use independent sessions to force competing orders.
3. Capture deadlock/timeout outcomes.
4. Run SQLite separate-connection equivalents.
5. Inject rollback/crash/failure at every boundary.
6. Test close-vs-payment, revoke-vs-AI, opt-out-vs-reminder and task-mutation-vs-reminder races.
7. Record database version, isolation level, driver behavior and test branch identity.

A successful static scan alone cannot close a concurrency proof.

## 7. Priority closure order

1. P255-01 fence persistence and exhaustive first-lock writer map.
2. P255-04 AI settlement/revoke/delete and preservation of in-flight evidence.
3. P255-06/07/08 payment/close serialization.
4. P255-13/14 G34 and ExternalOperation composition.
5. P255-10/11/12 reminder dispatch and task schedule CAS.
6. P255-16 backend parity and P255-19 runtime topology.
7. Remaining audit/readiness obligations.

Independent documentation and caller refresh may proceed in parallel. Implementation slices cannot be parallelized until shared UoW and lock order are frozen.

## 8. Open decisions and permissions

- O246-01..05: APPROVED.
- G148 Option A / O150-01..08: APPROVED.
- O203-01..06: APPROVED at architecture level; quota counting semantics OPEN.
- G34-O1..O5: OPEN.
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10: OPEN.
- O-113-01..10: OPEN.
- R241-D01..D07: OPEN.
- Global lock order: NOT PROVEN.
- Source/test/schema/DB/runtime permissions: NOT GRANTED by O246.

## 9. Non-actions

G255 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.